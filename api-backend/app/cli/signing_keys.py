"""Generate or inspect the CRM document signing key (Ed25519).

Usage:
    python -m app.cli.signing_keys generate [KEY_ID]   (default id: crm-YYYYMMDD-HHMMSS, UTC)
    python -m app.cli.signing_keys show [KEY_ID]       (default: the active key)
    docker compose exec api-backend python -m app.cli.signing_keys generate

The newest key signs unless CRM_SIGNING_KEY_ID pins another, so a generated key signs the
next document. Pin the old id first if PC doesn't have the new public key yet.

The public half is written to signing_keys/<key_id>/public.pem (under STORAGE_ROOT) for
SFTP handoff to PC; read the fingerprint out to them on the call. Startup also generates
a key if there is none. Private key material is never printed.
"""

from __future__ import annotations

import argparse

from app.core.signing import SigningUnavailable, active_key_id, ensure_key, key_paths, new_key_id


def _report(key_id: str, fp: str, *paths) -> None:
    for label, path in paths:
        print(f"{label}: {path}")
    print(f"key_id: {key_id}")
    print(f"active: {'yes' if active_key_id() == key_id else 'no'}")
    print(f"fingerprint: {fp}")
    print(f"fingerprint (spoken): {' '.join(fp[i:i + 4] for i in range(0, len(fp), 4))}")


def run(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("generate", "show"):
        sub.add_parser(name).add_argument("key_id", nargs="?")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "generate":
            key_id = args.key_id or new_key_id()
            priv, pub = key_paths(key_id)
            if priv.exists():
                raise SystemExit(f"{key_id}: a key already exists at {priv.parent}; choose a new key_id")
            fp, _ = ensure_key(key_id)
            _report(key_id, fp, ("private", priv), ("public", pub))
        else:
            key_id = args.key_id or active_key_id()
            if not key_id:
                raise SystemExit("no signing key yet; run `generate` or start the API once")
            priv, pub = key_paths(key_id)
            if not priv.exists():
                raise SystemExit(f"{key_id}: no key at {priv.parent}")
            fp, _ = ensure_key(key_id)  # verifies the pair, restores a missing public.pem
            _report(key_id, fp, ("public", pub))
    except (SigningUnavailable, ValueError) as exc:
        raise SystemExit(str(exc))


if __name__ == "__main__":
    run()
