#!/usr/bin/env python3
"""SH-08 part 2 (ADR-018): Ed25519 receipt-signature + checkpoint vectors over the part-1 chain, and a reference verifier.

usage: signature_vectors.py [--out DIR] [--check]

The key is TEST-ONLY (`sl-receipt-test-v1`), derived from a fixed public seed so the vectors are reproducible: it signs
nothing real, and the ledger refuses any key id containing `-test-` outside tests (ADR-018). All data is synthetic.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "packages" / "contracts" / "test-vectors" / "receipts"
_spec = importlib.util.spec_from_file_location("receipt_vectors", ROOT / "scripts" / "receipt_vectors.py")
assert _spec is not None and _spec.loader is not None
rv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rv)

KEY_ID = "sl-receipt-test-v1"
SEED = hashlib.sha256(b"SH-08 part 2 test-only receipt key; signs nothing real").digest()
CHECKPOINT_EXCLUDE = ("signature",)
VERDICTS = ("ok", "MALFORMED", "UNKNOWN_KEY", "BAD_SIGNATURE", "HASH_MISMATCH", "LINK_BROKEN", "CHECKPOINT_MISMATCH", "TRUNCATED")


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


_B64U = re.compile(r"[A-Za-z0-9_-]*")


def unb64u(s: str) -> bytes:
    """Strict base64url, no padding (ADR-018): one value has exactly one spelling. The stdlib decoder drops
    non-alphabet characters and ignores padding and the unused trailing bits, so a lenient verifier would accept
    several spellings of one signature; any of those raises ValueError here."""
    if not _B64U.fullmatch(s) or len(s) % 4 == 1:
        raise ValueError("not canonical base64url")
    b = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    if b64u(b) != s:
        raise ValueError("not canonical base64url (trailing bits)")
    return b


def test_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(SEED)


def public_jwk(key: Ed25519PrivateKey) -> dict:
    x = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return {"kty": "OKP", "crv": "Ed25519", "kid": KEY_ID, "x": b64u(x)}


def sign(key: Ed25519PrivateKey, hash_string: str) -> str:
    """ADR-018 option 1: Ed25519 over the UTF-8 bytes of the "sha256:<hex>" string."""
    return b64u(key.sign(hash_string.encode("utf-8")))


def checkpoint_hash(cp: dict) -> str:
    return rv.sha256(rv.jcs({k: v for k, v in cp.items() if k not in CHECKPOINT_EXCLUDE}))


def verify_signature(public_keys: dict[str, str], key_id: str, hash_string: str, signature: str) -> str:
    if key_id not in public_keys:
        return "UNKNOWN_KEY"  # resolve only from the pinned list, never trust the id alone
    try:
        Ed25519PublicKey.from_public_bytes(unb64u(public_keys[key_id])).verify(unb64u(signature), hash_string.encode("utf-8"))
    except (InvalidSignature, ValueError):
        return "BAD_SIGNATURE"
    return "ok"


def verify_checkpoint(chain: list[dict], cp: dict, public_keys: dict[str, str]) -> dict:
    """Closed verdicts. A good checkpoint makes truncation and suffix rewrites before it detectable (ADR-018 A3)."""
    required = ("checkpoint_version", "chain_scope", "count", "last_receipt_hash", "issued_at", "signature_key_id", "signature")
    if not isinstance(cp, dict) or any(k not in cp for k in required) or not isinstance(cp["count"], int):
        return {"verdict": "MALFORMED"}
    sig = verify_signature(public_keys, cp["signature_key_id"], checkpoint_hash(cp), cp["signature"])
    if sig != "ok":
        return {"verdict": sig}
    chain_verdict = rv.verify_chain(chain)
    if not chain_verdict.get("ok"):
        return {"verdict": chain_verdict["reason"], "index": chain_verdict["index"]}  # MALFORMED / HASH_MISMATCH / LINK_BROKEN
    if len(chain) < cp["count"]:
        return {"verdict": "TRUNCATED"}
    if chain[cp["count"] - 1]["receipt_hash"] != cp["last_receipt_hash"]:
        return {"verdict": "CHECKPOINT_MISMATCH"}
    out = {"verdict": "ok"}
    if len(chain) > cp["count"]:
        out["limitation"] = "receipts after the checkpoint are not anchored"
    return out


def vectors() -> dict:
    key = test_key()
    pub = public_jwk(key)
    keys = {KEY_ID: pub["x"]}
    chain = [e["receipt"] for e in rv.chain_vectors()["receipts"]]
    signed = [{"receipt_hash": r["receipt_hash"], "signature": sign(key, r["receipt_hash"])} for r in chain]
    cp = {"checkpoint_version": "1.0", "chain_scope": "5e000901-0000-4000-8000-000000000901", "count": len(chain),
          "last_receipt_hash": chain[-1]["receipt_hash"], "issued_at": "2026-10-30T12:00:06.000Z", "signature_key_id": KEY_ID}
    cp_hash = checkpoint_hash(cp)
    cp["signature"] = sign(key, cp_hash)

    def forged():
        c = dict(cp)
        c["signature"] = ("A" if c["signature"][0] != "A" else "B") + c["signature"][1:]
        return c

    def other(field, value):
        c = dict(cp)
        c[field] = value
        return c

    tamper = [
        {"name": "good", "chain": "full", "checkpoint": cp},
        {"name": "forged_signature", "chain": "full", "checkpoint": forged()},
        {"name": "unknown_key_id", "chain": "full", "checkpoint": other("signature_key_id", "sl-receipt-test-v2")},
        {"name": "count_edited_after_signing", "chain": "full", "checkpoint": other("count", 4)},
        {"name": "dropped_tail_before_checkpoint", "chain": "first4", "checkpoint": cp},
        {"name": "checkpoint_names_another_head", "chain": "full",
         "checkpoint": (lambda c: c | {"signature": sign(key, checkpoint_hash(c))})(
             {k: v for k, v in cp.items() if k != "signature"} | {"last_receipt_hash": chain[3]["receipt_hash"]})},
        {"name": "checkpoint_missing_signature", "chain": "full", "checkpoint": {k: v for k, v in cp.items() if k != "signature"}},
    ]
    for t in tamper:
        t["expect"] = verify_checkpoint(chain if t["chain"] == "full" else chain[:4], t["checkpoint"], keys)["verdict"]

    r0, r1 = signed[0], signed[1]
    sig = r0["signature"]
    flip = lambda c: "A" if c != "A" else "B"  # noqa: E731
    # 64 bytes = 86 chars; the last carries 4 unused bits, zero in the canonical spelling
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    trailing = sig[:-1] + alphabet[alphabet.index(sig[-1]) | 1]

    def case(name, signature=sig, receipt_hash=r0["receipt_hash"], key_id=KEY_ID):
        return {"name": name, "signature_key_id": key_id, "receipt_hash": receipt_hash, "signature": signature}

    receipt_tamper = [
        case("good"),
        case("forged_signature", signature=flip(sig[0]) + sig[1:]),
        case("signature_of_another_receipt", signature=r1["signature"]),
        case("hash_edited_after_signing", receipt_hash=r1["receipt_hash"]),
        case("unknown_key_id", key_id="sl-receipt-test-v2"),
        case("truncated_signature", signature=sig[:-2]),
        case("padded_signature", signature=sig + "=="),
        case("non_alphabet_char", signature=sig[:40] + "*" + sig[40:]),
        case("non_canonical_trailing_bits", signature=trailing),
    ]
    for t in receipt_tamper:
        t["expect"] = verify_signature(keys, t["signature_key_id"], t["receipt_hash"], t["signature"])
    return {
        "$comment": "SH-08 part 2 / ADR-018: Ed25519 over the UTF-8 bytes of receipt_hash (receipts) and of checkpoint_hash "
                    "(sha256 over the JCS of the checkpoint minus `signature`); base64url, no padding, canonical (one spelling: "
                    "padding, non-alphabet characters or non-zero trailing bits are BAD_SIGNATURE). TEST-ONLY key "
                    "sl-receipt-test-v1 from a fixed public seed: never use it for anything real. Chain = chain.json. "
                    "Verdicts are a closed set. Generated by scripts/signature_vectors.py; do not edit.",
        "verdicts": list(VERDICTS),
        "test_key": {"public_jwk": pub, "private_seed_b64url": b64u(SEED)},
        "receipt_signatures": signed,
        "checkpoint": {"checkpoint": cp, "checkpoint_hash": cp_hash},
        "tamper": tamper,
        "receipt_signature_tamper": receipt_tamper,
    }


def render() -> dict[str, str]:
    return {"signatures.json": json.dumps(vectors(), indent=1, ensure_ascii=False) + "\n"}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="exit 1 if --out differs from a fresh run; write nothing")
    args = ap.parse_args(argv)
    stale = []
    for name, text in render().items():
        path = args.out / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            path.write_text(text, encoding="utf-8")
    if stale:
        print("stale signature vectors: " + ", ".join(stale) + " (run scripts/signature_vectors.py)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
