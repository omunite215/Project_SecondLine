#!/usr/bin/env python3
"""OM-04 (§5 §12, ADR-019): replace a namespace with a fresh one holding the same (or another) world bundle.

    make reset NS=<id> BUNDLE=<world_bundle.json>

Namespaces are write-once and retiring keeps their rows (ADR-019 Addendum A), so "drop + reload" means:
POST /admin/v1/ns (new) → POST /admin/v1/ns/{new}:load (the bundle) → DELETE /admin/v1/ns/{old} (retire), in that
order, so a bundle the loader refuses leaves the old namespace untouched. Prints the new namespace and its state hash.
The operator token comes from LEDGER_OPERATOR_TOKEN or the .env file and is never printed; a redirect is refused.
Exit 0 = done, 1 = the ledger refused or is unreachable, 2 = bad arguments (nothing sent). Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_receipts import _OPENER, token  # noqa: E402  (same credential source + no-redirect opener)

ROOT = Path(__file__).resolve().parents[1]


def call(base: str, method: str, path: str, tok: str, body: bytes | None = None) -> dict:
    req = urllib.request.Request(base.rstrip("/") + path, data=body, method=method,
                                 headers={"Authorization": "Bearer " + tok, "Accept": "application/json",
                                          "Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        code = ""
        try:
            code = json.loads(e.read()).get("error_code", "")
        except (ValueError, AttributeError):
            pass
        raise SystemExit(f"reset_ns: {method} {path} -> {e.code} {code}".rstrip()) from None
    except urllib.error.URLError as e:
        raise SystemExit(f"reset_ns: ledger unreachable at {base} ({e.reason}); start it with make up PROFILES=\"core app\"") from None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="reset_ns.py")
    ap.add_argument("--ns", required=True)
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--base", default=os.environ.get("LEDGER_ADMIN_URL", "http://127.0.0.1:8081"))
    ap.add_argument("--env", default=str(ROOT / ".env"))
    a = ap.parse_args(argv)
    try:
        old = str(uuid.UUID(a.ns))
    except ValueError:
        print(f"reset_ns: NS must be a namespace uuid, got {a.ns!r}", file=sys.stderr)
        return 2
    try:
        raw = Path(a.bundle).read_bytes()
        json.loads(raw)
    except (OSError, ValueError) as e:
        print(f"reset_ns: BUNDLE must be a readable JSON world bundle ({type(e).__name__}: {a.bundle})", file=sys.stderr)
        return 2
    tok = token(Path(a.env))
    if not tok:
        print("reset_ns: no LEDGER_OPERATOR_TOKEN (environment or .env); run make bootstrap", file=sys.stderr)
        return 1
    try:
        new = call(a.base, "POST", "/admin/v1/ns", tok)["ns"]
        loaded = call(a.base, "POST", f"/admin/v1/ns/{new}:load", tok, raw)
        call(a.base, "DELETE", f"/admin/v1/ns/{old}", tok)
    except SystemExit as e:
        print(e.code, file=sys.stderr)
        return 1
    print(f"ns {new} loaded (state_hash {loaded.get('state_hash', '?')}); retired {old}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
