"""Ed25519 signing of CRM contract documents.

Every document we write carries `integrity = {"body_sha256", "key_id", "signature"}`:
SHA-256 and an Ed25519 signature (standard base64) over the canonical body.

Key layout, under the `signing_keys` storage bucket:

    signing_keys/<key_id>/private.pem   PKCS8, unencrypted, mode 0600
    signing_keys/<key_id>/public.pem    SubjectPublicKeyInfo, shareable
    (the <key_id> directory is mode 0755 so public.pem can be fetched over SFTP)

The active key is CRM_SIGNING_KEY_ID when set, otherwise the newest key_id subdir that
still holds a private.pem. Rotation = generate a new key_id; being the newest, it signs the
very next document (no restart: the folder is re-read on every sign). To keep the old key
signing until PC has the new public key, pin CRM_SIGNING_KEY_ID to the old id first. The
old private.pem is deleted by hand; its public.pem stays so old documents remain verifiable.

No passphrase, by decision. Ceiling: anyone who can read the folder or its backups can
sign as us.
"""

import base64
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
    load_pem_public_key,
)

from app.core.config import get_settings
from app.core.storage import Bucket, _bucket_root

KEY_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class SigningUnavailable(RuntimeError):
    pass


def canonical_body(doc: dict) -> bytes:
    body = {k: v for k, v in doc.items() if k != "integrity"}
    return json.dumps(
        body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def body_sha256(doc: dict) -> str:
    return hashlib.sha256(canonical_body(doc)).hexdigest()


def key_paths(key_id: str) -> tuple[Path, Path]:
    if not KEY_ID_RE.match(key_id) or key_id in (".", ".."):
        raise ValueError(f"invalid key_id: {key_id!r}")
    d = _bucket_root(Bucket.SIGNING_KEYS) / key_id
    return d / "private.pem", d / "public.pem"


def new_key_id() -> str:
    """A fresh id for a key nobody named, e.g. crm-20261202-034501 (UTC)."""
    return datetime.now(timezone.utc).strftime("crm-%Y%m%d-%H%M%S")


def active_key_id() -> str | None:
    """CRM_SIGNING_KEY_ID if set, else the newest key_id subdir holding a private.pem; None if none."""
    override = get_settings().crm_signing_key_id
    if override:
        return override
    root = _bucket_root(Bucket.SIGNING_KEYS)
    keys = [p for p in root.glob("*/private.pem") if KEY_ID_RE.match(p.parent.name)]
    if not keys:
        return None
    # ponytail: "newest" = private.pem mtime (written once, never touched again). A restore that
    # resets mtimes can reorder keys; pin CRM_SIGNING_KEY_ID if that ever happens.
    return max(keys, key=lambda p: (p.stat().st_mtime, p.parent.name)).parent.name


def _der(public_key: Ed25519PublicKey) -> bytes:
    return public_key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)


def _load_public(pem: bytes) -> Ed25519PublicKey:
    key = load_pem_public_key(pem)
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("not an Ed25519 public key")
    return key


def fingerprint(public_key_pem: bytes) -> str:
    return hashlib.sha256(_der(_load_public(public_key_pem))).hexdigest()


def _load_private(path: Path) -> Ed25519PrivateKey:
    key = load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SigningUnavailable(f"{path}: not an Ed25519 private key")
    return key


def _write_new(path: Path, data: bytes, mode: int) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags, mode), "wb") as f:
        f.write(data)


def _public_pem(public_key: Ed25519PublicKey) -> bytes:
    return public_key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)


def ensure_key(key_id: str) -> tuple[str, bool]:
    """Create the pair if absent. Returns (public-key fingerprint, created)."""
    priv_path, pub_path = key_paths(key_id)
    has_priv, has_pub = priv_path.exists(), pub_path.exists()
    if not has_priv and not has_pub:
        priv_path.parent.mkdir(parents=True, exist_ok=True)
        # 0755, not 0700: the container runs as root and public.pem is fetched over SFTP as another
        # user. private.pem's own 0600 is what protects the key. (no-op on Windows)
        os.chmod(priv_path.parent, 0o755)
        key = Ed25519PrivateKey.generate()
        _write_new(
            priv_path,
            key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()),
            0o600,
        )
        pub_pem = _public_pem(key.public_key())
        _write_new(pub_path, pub_pem, 0o644)
        return fingerprint(pub_pem), True
    if not has_priv:
        raise SigningUnavailable(
            f"{key_id}: public.pem exists without private.pem; "
            "refusing to mint a new key under an id PC may already hold"
        )
    key = _load_private(priv_path)
    if not has_pub:
        pub_pem = _public_pem(key.public_key())
        _write_new(pub_path, pub_pem, 0o644)
        return fingerprint(pub_pem), False
    pub_pem = pub_path.read_bytes()
    if _der(_load_public(pub_pem)) != _der(key.public_key()):
        raise SigningUnavailable(f"{key_id}: private.pem and public.pem do not match")
    return fingerprint(pub_pem), False


# Cached per key_id: deleting or replacing a key file needs a restart to take effect.
@lru_cache(maxsize=4)
def _active_key(key_id: str) -> Ed25519PrivateKey:
    path = key_paths(key_id)[0]
    if not path.exists():
        raise SigningUnavailable(f"{key_id}: private.pem not found")
    return _load_private(path)


def signing_available() -> bool:
    key_id = active_key_id()
    if not key_id:
        return False
    try:
        _active_key(key_id)
    except (SigningUnavailable, ValueError):
        return False
    return True


def sign(doc: dict) -> dict:
    key_id = active_key_id()
    if not key_id:
        raise SigningUnavailable("no signing key: none generated and CRM_SIGNING_KEY_ID is not set")
    try:
        key = _active_key(key_id)
    except ValueError as e:
        raise SigningUnavailable(str(e)) from e
    body = canonical_body(doc)
    doc["integrity"] = {
        "body_sha256": hashlib.sha256(body).hexdigest(),
        "key_id": key_id,
        "signature": base64.b64encode(key.sign(body)).decode("ascii"),
    }
    return doc


def verify(doc: dict, public_key_pem: bytes) -> bool:
    try:
        key = _load_public(public_key_pem)
        integrity = doc["integrity"]
        if integrity["body_sha256"] != body_sha256(doc):
            return False
        key.verify(base64.b64decode(integrity["signature"], validate=True), canonical_body(doc))
    except (InvalidSignature, KeyError, TypeError, ValueError):
        return False
    return True
