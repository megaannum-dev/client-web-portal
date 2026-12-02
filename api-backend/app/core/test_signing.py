import os

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.core import signing
from app.core.config import get_settings


def _reset() -> None:
    get_settings.cache_clear()
    signing._active_key.cache_clear()


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("CRM_SIGNING_KEY_ID", "test-key")
    _reset()
    yield
    _reset()


def _pub() -> bytes:
    return signing.key_paths("test-key")[1].read_bytes()


def test_ensure_key_creates_then_reuses():
    fp, created = signing.ensure_key("test-key")
    priv, pub = signing.key_paths("test-key")
    assert created and priv.exists() and pub.exists()
    assert signing.ensure_key("test-key") == (fp, False)


def test_sign_then_verify():
    signing.ensure_key("test-key")
    doc = signing.sign({"a": 1})
    assert signing.verify(doc, _pub())
    assert doc["integrity"]["body_sha256"] == signing.body_sha256(doc)
    assert doc["integrity"]["key_id"] == "test-key"


def test_tampered_doc_fails():
    signing.ensure_key("test-key")
    doc = signing.sign({"a": 1})
    doc["a"] = 2
    assert not signing.verify(doc, _pub())


def test_other_key_fails():
    signing.ensure_key("test-key")
    doc = signing.sign({"a": 1})
    other = Ed25519PrivateKey.generate().public_key().public_bytes(
        Encoding.PEM, PublicFormat.SubjectPublicKeyInfo
    )
    assert not signing.verify(doc, other)


def test_canonical_body_ignores_integrity_and_order():
    assert signing.canonical_body({"b": 1, "a": 2}) == signing.canonical_body(
        {"a": 2, "b": 1, "integrity": {}}
    )


def test_nan_refused():
    with pytest.raises(ValueError):
        signing.canonical_body({"x": float("nan")})


@pytest.mark.parametrize("bad", ["../x", ".."])
def test_bad_key_id(bad):
    with pytest.raises(ValueError):
        signing.key_paths(bad)


def test_missing_public_is_restored():
    fp, _ = signing.ensure_key("test-key")
    signing.key_paths("test-key")[1].unlink()
    assert signing.ensure_key("test-key") == (fp, False)


def test_missing_private_refuses():
    signing.ensure_key("test-key")
    signing.key_paths("test-key")[0].unlink()
    with pytest.raises(signing.SigningUnavailable):
        signing.ensure_key("test-key")


def _no_override(monkeypatch):
    monkeypatch.delenv("CRM_SIGNING_KEY_ID")
    _reset()


def _make(key_id, mtime):
    signing.ensure_key(key_id)
    os.utime(signing.key_paths(key_id)[0], (mtime, mtime))


def test_no_override_and_no_key_unavailable(monkeypatch):
    _no_override(monkeypatch)
    assert signing.active_key_id() is None
    assert not signing.signing_available()
    with pytest.raises(signing.SigningUnavailable):
        signing.sign({"a": 1})


def test_newest_key_signs_by_default(monkeypatch):
    _no_override(monkeypatch)
    _make("old", 1_000_000)
    _make("new", 2_000_000)
    assert signing.active_key_id() == "new"
    assert signing.sign({"a": 1})["integrity"]["key_id"] == "new"


def test_retired_key_is_skipped(monkeypatch):
    _no_override(monkeypatch)
    _make("old", 1_000_000)
    _make("new", 2_000_000)
    signing.key_paths("new")[0].unlink()  # private.pem deleted = retired
    assert signing.active_key_id() == "old"


def test_override_beats_newest():
    _make("test-key", 1_000_000)
    _make("newer", 2_000_000)
    assert signing.active_key_id() == "test-key"


def test_new_key_id_is_valid():
    assert signing.KEY_ID_RE.match(signing.new_key_id())


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_private_key_mode():
    signing.ensure_key("test-key")
    assert signing.key_paths("test-key")[0].stat().st_mode & 0o777 == 0o600
