"""Canonical bytes + sha256 for factory outputs (KG-03: same seed ⇒ same bytes ⇒ same hash).

RFC 8785 JCS: keys sorted by UTF-16 code units (not code points), compact separators, UTF-8. Values are only
strings, ints, bools, lists and objects (decimals are strings, golden rule 3); a float is rejected outright.
The split MANIFEST `snapshot_hash` is sha256 over these bytes, the digest the ledger checks on
`:load?bundle_sha256=` (OM-15). Pinned by `test_KG_04_canonical_bytes_equal_rfc8785_jcs` (SH-08 vectors).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

_MAX_SAFE_INT = 2**53 - 1


def _reject_floats(obj: Any) -> None:
    if isinstance(obj, float):
        raise TypeError(f"float in factory output: {obj!r} (use a decimal string)")
    # JCS serialises numbers as IEEE-754 doubles: an int outside ±(2^53 - 1) would hash differently (Om #57)
    if isinstance(obj, int) and not isinstance(obj, bool) and abs(obj) > _MAX_SAFE_INT:
        raise TypeError(f"int beyond the IEEE-754 safe range in factory output: {obj!r} (use a decimal string)")
    if isinstance(obj, dict):
        for v in obj.values():
            _reject_floats(v)
    elif isinstance(obj, list):
        for v in obj:
            _reject_floats(v)


def _jcs_order(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _jcs_order(obj[k]) for k in sorted(obj, key=lambda k: k.encode("utf-16-be"))}
    if isinstance(obj, list):
        return [_jcs_order(v) for v in obj]
    return obj


def dumps(obj: Any) -> bytes:
    _reject_floats(obj)
    return json.dumps(_jcs_order(obj), separators=(",", ":"), ensure_ascii=False).encode()


def sha256_ref(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(dumps(obj)).hexdigest()


def pretty(obj: Any) -> str:
    """Stable on-disk form (sorted, indented); hashes are always taken over `dumps`, not this."""
    _reject_floats(obj)
    return json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False) + "\n"
