#!/usr/bin/env python3
"""OM-14 review #100 (ADR-018 Addendum A): write the contracted public-key list (receipts/public_keys.schema.json) for
the receipt signing key `make bootstrap` generated, so an independent verifier (KG-12) pins keys the contracted way.

    python3 scripts/receipt_keys.py secrets/receipt-signing.pub.jwk secrets/receipt-public-keys.json

Stdlib only. Reads the PUBLIC half only and refuses a JWK with a private member. Never rewrites an existing list: a
re-run with the same key is a no-op (not_before stays put); a different key is refused, because rotation means adding
a window by hand, not silently swapping the key a verifier pinned.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

KID = re.compile(r"^sl-receipt-[a-z0-9]+(-[a-z0-9]+)*-v[0-9]+$")
X = re.compile(r"^[A-Za-z0-9_-]{43}$")


def fail(msg: str) -> int:
    print(f"receipt_keys: {msg}", file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return fail("usage: receipt_keys.py <public.jwk> <out.json>")
    src, out = Path(argv[0]), Path(argv[1])
    try:
        k = json.loads(src.read_text())
    except (OSError, json.JSONDecodeError) as e:
        return fail(f"cannot read {src}: {type(e).__name__}")
    if not isinstance(k, dict) or set(k) - {"kty", "crv", "x", "kid"}:
        return fail(f"{src} is not a public Ed25519 JWK (only kty, crv, x, kid are allowed; a private member is refused)")
    if k.get("kty") != "OKP" or k.get("crv") != "Ed25519" or not X.match(str(k.get("x", ""))) or not KID.match(str(k.get("kid", ""))):
        return fail(f"{src}: need kty OKP, crv Ed25519, a 32-byte x and a kid sl-receipt-<env>-v<N>")
    if out.exists():
        try:
            have = json.loads(out.read_text())
            xs = {e["public_key"]["x"] for e in have["keys"]}
        except (OSError, json.JSONDecodeError, KeyError, TypeError):
            return fail(f"{out} exists but is not a public-key list; move it aside first")
        if k["x"] in xs:
            return 0
        return fail(f"{out} does not hold the current key {k['kid']}; rotate by adding a key window by hand (ADR-018)")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {"key_list_version": "1.0",
           "keys": [{"key_id": k["kid"], "public_key": {"kty": "OKP", "crv": "Ed25519", "kid": k["kid"], "x": k["x"]},
                     "not_before": now, "not_after": None}]}
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1) + "\n")
    tmp.replace(out)
    print(f"wrote {out} ({k['kid']})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
