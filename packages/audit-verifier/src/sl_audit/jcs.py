"""RFC 8785 JSON Canonicalization Scheme, restricted to integers (golden rule 3: money is a decimal string).

Written from the RFC and the SH-08 vectors, deliberately not shared with the Java ledger, the factory or
scripts/receipt_vectors.py: an independent verifier has to be able to disagree with them (KG-12).

Rejected (JcsError): any non-integer number (1.5, 1.0, 1e2, NaN), integers outside ±(2**53 - 1) (I-JSON),
lone surrogates in strings or keys, duplicate keys, and trailing tokens.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

MAX_SAFE = 2**53 - 1
_SHORT = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


class JcsError(ValueError):
    """The input can't be canonicalized under the SH-08 profile."""


def _reject_float(text: str) -> Any:
    raise JcsError(f"non-integer number {text!r}")


def _reject_constant(text: str) -> Any:
    raise JcsError(f"non-JSON constant {text!r}")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise JcsError(f"duplicate key {k!r}")
        out[k] = v
    return out


def parse(text: str) -> Any:
    """Strict parse of raw JSON text under the profile (the checks json.loads alone doesn't make)."""
    try:
        value = json.loads(
            text, parse_float=_reject_float, parse_constant=_reject_constant, object_pairs_hook=_no_duplicates
        )
    except JcsError:
        raise
    except ValueError as e:  # includes trailing tokens ("Extra data") and syntax errors
        raise JcsError(str(e)) from e
    _check(value)
    return value


def _check_str(s: str) -> None:
    try:
        s.encode("utf-8")
    except UnicodeEncodeError as e:
        raise JcsError("lone surrogate in string") from e


def _check(o: Any) -> None:
    if isinstance(o, bool) or o is None:
        return
    if isinstance(o, int):
        if not -MAX_SAFE <= o <= MAX_SAFE:
            raise JcsError(f"integer outside the I-JSON safe range: {o}")
        return
    if isinstance(o, float):
        raise JcsError(f"non-integer number {o!r}")
    if isinstance(o, str):
        _check_str(o)
        return
    if isinstance(o, list):
        for v in o:
            _check(v)
        return
    if isinstance(o, dict):
        for k, v in o.items():
            if not isinstance(k, str):
                raise JcsError("object key is not a string")
            _check_str(k)
            _check(v)
        return
    raise JcsError(f"not a JSON value: {type(o).__name__}")


def _string(s: str) -> str:
    out = []
    for ch in s:
        if ch in _SHORT:
            out.append(_SHORT[ch])
        elif ord(ch) < 0x20:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _serialize(o: Any) -> str:
    if o is True:
        return "true"
    if o is False:
        return "false"
    if o is None:
        return "null"
    if isinstance(o, int):
        return str(o)
    if isinstance(o, str):
        return _string(o)
    if isinstance(o, list):
        return "[" + ",".join(_serialize(v) for v in o) + "]"
    # RFC 8785 §3.2.3: keys sorted by their UTF-16 code units, not by code point.
    keys = sorted(o, key=lambda k: k.encode("utf-16-be"))
    return "{" + ",".join(_string(k) + ":" + _serialize(o[k]) for k in keys) + "}"


def canonicalize(value: Any) -> str:
    """JCS of an already-parsed value (floats and other non-profile values raise JcsError)."""
    _check(value)
    return _serialize(value)


def canonicalize_text(text: str) -> str:
    return _serialize(parse(text))


def sha256_ref(canonical: str) -> str:
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
