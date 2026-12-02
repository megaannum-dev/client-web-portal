"""Generate or inspect the CRM document signing key (Ed25519).

Usage:
    python -m app.cli.signing_keys generate KEY_ID
    python -m app.cli.signing_keys show KEY_ID
    docker compose exec api-backend python -m app.cli.signing_keys generate crm-2026-12

The public half is written to signing_keys/<key_id>/public.pem (under
STORAGE_ROOT) for SFTP handoff to PC; read the fingerprint out to them on the
call. Setting CRM_SIGNING_KEY_ID and restarting also generates the key at
startup. Private key material is never printed.
"""

from __future__ import annotations

import argparse

from app.core.signing import SigningUnavailable, ensure_key, key_paths


def _report(key_id: str, fp: str, *paths) -> None:
    for label, path in paths:
        print(f"{label}: {path}")
    print(f"key_id: {key_id}")
    print(f"fingerprint: {fp}")
    print(f"fingerprint (spoken): {' '.join(fp[i:i + 4] for i in range(0, len(fp), 4))}")


def run(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("generate", "show"):
        sub.add_parser(name).add_argument("key_id")
    args = parser.parse_args(argv)

    try:
        priv, pub = key_paths(args.key_id)
        if args.cmd == "generate":
            if priv.exists():
                raise SystemExit(
                    f"{args.key_id}: a key already exists at {priv.parent}; choose a new key_id"
                )
            fp, _ = ensure_key(args.key_id)
            _report(args.key_id, fp, ("private", priv), ("public", pub))
        else:
            if not priv.exists():
                raise SystemExit(f"{args.key_id}: no key at {priv.parent}")
            fp, _ = ensure_key(args.key_id)  # verifies the pair, restores a missing public.pem
            _report(args.key_id, fp, ("public", pub))
    except (SigningUnavailable, ValueError) as exc:
        raise SystemExit(str(exc))


if __name__ == "__main__":
    run()
