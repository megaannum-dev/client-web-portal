"""BE-5 — File storage adapter + the ``Bucket`` registry.

The DB stores only opaque ``storage_key`` strings, always relative to a
single bucket. Swapping ``LocalStorage`` -> ``NasStorage`` requires changes
only here — nothing in a feature package changes.

Active implementation is chosen by ``STORAGE_BACKEND`` (default: ``local``).

Imports only ``app.core.config`` + stdlib — never a feature package
(``app.libs...``). See proposal seam §7.1(b).
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, NamedTuple, Protocol

from fastapi import HTTPException, status

from app.core.config import get_settings


class Bucket(StrEnum):
    MARKETING = "marketing"  # model_materials.storage_key
    KYC = "kyc"  # onboarding_documents.storage_key
    CONTACT_LOG = "contact_log"  # client_contact_logs.doc_storage_key
    REPORTS = "reports"  # EoD + EoM report files
    LEGAL = "legal"  # read-only drop zone, no metadata table
    STATEMENTS = "statements"  # read-only drop zone, no metadata table
    CHAT = "chat"  # chat_attachments.storage_key
    IB_FLEX = "ib_flex"  # IB Flex statement XML, written by the daily ingest job
    IC_NOTES = "ic_notes"  # ic_notes.storage_key
    SIGNING_KEYS = "signing_keys"  # CRM Ed25519 key pairs, one subdir per key_id; see app/core/signing.py
    SOP = "sop"  # sop_versions.storage_key


class StoredFile(NamedTuple):
    key: str
    filename: str
    size_bytes: int | None
    modified_at: datetime | None
    category: str | None  # immediate sub-folder name; None at the listed dir's own root


class FileStorage(Protocol):
    def save(
        self,
        stream: BinaryIO,
        *,
        suggested_name: str,
        content_type: str | None = None,
        subdir: str | None = None,
    ) -> str:
        """Persist *stream* and return an opaque, bucket-relative storage_key."""
        ...

    def open(self, storage_key: str) -> BinaryIO:
        """Return a readable binary stream for *storage_key*."""
        ...

    def list(self, subdir: str) -> list[StoredFile]:
        """Enumerate files under `subdir`, one level deep. Never raises for a
        missing directory — returns []."""
        ...

    def save_at(self, stream: BinaryIO, key: str) -> str:
        """Persist *stream* at exactly *key*, replacing whatever is there."""
        ...

    def delete(self, storage_key: str) -> None:
        """Remove the object at *storage_key*. Missing object is not an error."""
        ...


class LocalStorage:
    """Writes files to a configured filesystem mount — one root per bucket."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)

    def save(
        self,
        stream: BinaryIO,
        *,
        suggested_name: str,
        content_type: str | None = None,
        subdir: str | None = None,
    ) -> str:
        # Build a unique key so we never overwrite on re-upload.
        # .name drops any directory part of the caller-supplied name; _resolve is
        # the backstop for a hostile `subdir`.
        key_body = f"{uuid.uuid4().hex}_{Path(suggested_name).name}"
        key = f"{subdir}/{key_body}" if subdir else key_body
        dest = self._resolve(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as fh:
            fh.write(stream.read())
        return key

    def save_at(self, stream: BinaryIO, key: str) -> str:
        """Persist *stream* at exactly *key*, replacing whatever is there.

        Unlike `save()`, which deliberately prefixes `uuid4().hex` so an upload
        never overwrites, this is for a file that must have a deterministic,
        discoverable name and must be replaceable on re-ingest.
        """
        dest = self._resolve(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Sweep orphaned *.tmp siblings left by a crashed run before writing.
        for orphan in dest.parent.glob("*.tmp"):
            orphan.unlink(missing_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        with tmp.open("wb") as fh:
            fh.write(stream.read())
        os.replace(tmp, dest)  # atomic only within one filesystem — tmp must live in dest's dir
        return key

    def _resolve(self, storage_key: str) -> Path:
        """Resolve a bucket-relative key to an absolute path, refusing anything
        that escapes the bucket root. TRUST BOUNDARY — not simplified away."""
        root = self._root.resolve()
        target = (root / storage_key).resolve()
        if target != root and root not in target.parents:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown storage key")
        return target

    def open(self, storage_key: str) -> BinaryIO:
        return self._resolve(storage_key).open("rb")  # caller is responsible for closing

    def delete(self, storage_key: str) -> None:
        target = self._resolve(storage_key)
        target.unlink(missing_ok=True)
        # Prune the now-empty parent dir (e.g. a deleted SOP's per-doc subdir) so
        # deletes don't leave empty folders behind. Never the bucket root itself.
        parent = target.parent
        if parent != self._root.resolve():
            try:
                parent.rmdir()  # only succeeds when empty
            except OSError:
                pass  # not empty (sibling versions remain) or already gone

    def list(self, subdir: str) -> list[StoredFile]:
        base = self._root / subdir
        if not base.is_dir():
            return []
        out: list[StoredFile] = []
        for entry in base.iterdir():
            if entry.is_file():
                stat = entry.stat()
                out.append(
                    StoredFile(
                        key=f"{subdir}/{entry.name}",
                        filename=entry.name,
                        size_bytes=stat.st_size,
                        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
                        category=None,
                    )
                )
            elif entry.is_dir():
                for child in entry.iterdir():
                    if child.is_file():
                        stat = child.stat()
                        out.append(
                            StoredFile(
                                key=f"{subdir}/{entry.name}/{child.name}",
                                filename=child.name,
                                size_bytes=stat.st_size,
                                modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
                                category=entry.name,
                            )
                        )
        return sorted(
            out,
            key=lambda f: f.modified_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )


class NasStorage:
    """Placeholder — swap in once NAS share/credentials are confirmed."""

    def save(
        self,
        stream: BinaryIO,
        *,
        suggested_name: str,
        content_type: str | None = None,
        subdir: str | None = None,
    ) -> str:
        raise NotImplementedError("NasStorage is not yet configured")

    def open(self, storage_key: str) -> BinaryIO:
        raise NotImplementedError("NasStorage is not yet configured")

    def list(self, subdir: str) -> list[StoredFile]:
        raise NotImplementedError("NasStorage is not yet configured")

    def save_at(self, stream: BinaryIO, key: str) -> str:
        raise NotImplementedError("NasStorage is not yet configured")

    def delete(self, storage_key: str) -> None:
        raise NotImplementedError("NasStorage is not yet configured")


def _bucket_root(bucket: Bucket) -> Path:
    """Per-bucket override if set, else `{storage_root}/{bucket.value}`.
    The setting name is `storage_root_{bucket.value}` for every member — no mapping table."""
    s = get_settings()
    override = getattr(s, f"storage_root_{bucket.value}")
    return Path(override) if override else Path(s.storage_root) / bucket.value


@lru_cache(maxsize=None)
def get_storage(bucket: Bucket) -> FileStorage:
    """The active FileStorage for one bucket. Cached per bucket, so each root is
    mkdir-ed exactly once per process (LocalStorage.__init__)."""
    if get_settings().storage_backend.lower() == "nas":
        return NasStorage()
    return LocalStorage(_bucket_root(bucket))


def client_folder(name: str, uid: str, *, bucket: Bucket) -> str:
    """The per-client directory name inside *bucket*: `{Slug_Name}_{uid[-8:]}`.

    RESOLVE-THEN-CREATE (D-10, BE-8): glob `*_{uid[-8:]}` in the bucket root
    first and reuse an existing directory if one is found. A client rename
    therefore never strands the old folder or splits a client across two
    directories; only a client with no folder yet gets a freshly-slugged name.

    The uid suffix is the TRAILING 8 chars: real firebase uids are random
    throughout, but any sequential/test uid scheme is distinguished at the end
    (the reason recorded at the former onboarding/repository.py:274-276).
    """
    suffix = uid[-8:]
    root = _bucket_root(bucket)
    for existing in sorted(root.glob(f"*_{suffix}")):
        if existing.is_dir():
            return existing.name
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_") or "client"
    return f"{slug}_{suffix}"
