"""Signatures, checkpoints and anchors (KG-12 part 2, ADR-018, SH-08 part 2 vectors).

- Receipt signature: Ed25519 over the UTF-8 bytes of `receipt_hash`.
- Checkpoint signature: Ed25519 over the UTF-8 bytes of checkpoint_hash = sha256 over the JCS of the checkpoint minus
  `signature` (receipts/checkpoint.schema.json `x-checkpoint-hash.exclude`).
- Signatures are base64url with no padding, in one canonical spelling: padding, a non-alphabet character or non-zero
  trailing bits is BAD_SIGNATURE (SH-08 vector comment).
- Keys come only from a pinned public-key list (receipts/public_keys.schema.json), never from a receipt or checkpoint.
  A signature counts only under the key whose `key_id` equals `signature_key_id` and whose [not_before, not_after]
  window contains the signed `issued_at`.
- Key ids containing `-test-` (the published SH-08 key `sl-receipt-test-v1`) are refused unless the caller passes
  `allow_test_keys` (tests only). A refused or out-of-window key is UNKNOWN_KEY with a `detail`, because the vectors'
  verdict set is closed: there is no trusted key for that id at that time.
- The published TEST key is also refused by its public key (`x`), as the ledger's ReceiptSigner.PUBLISHED_TEST_KEYS
  does, so a key list that maps another key id to it is refused too.
- Anchor (ADR-018 Addendum A): the ledger writes each checkpoint after commit to
  `<SL_RECEIPT_ANCHOR_DIR>/<run_id>/<count>.json` as JCS + "\n" (CheckpointWriter, #100). `anchor_bytes` is that
  exact content; the verifier requires byte equality for every checkpoint it verifies.

All structural checks hold the contract as data, like chain.FIELDS, so the verifier stays stdlib-only;
tests/test_kg_12_part2.py pins them to the schemas.
"""

from __future__ import annotations

import base64
import binascii
import re
from datetime import datetime
from typing import Any

from sl_audit import ed25519
from sl_audit.chain import PATTERNS
from sl_audit.jcs import JcsError, canonicalize, sha256_ref

KEY_ID_RE = re.compile(r"^sl-receipt-[a-z0-9]+(-[a-z0-9]+)*-v[0-9]+$")
B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")
_UUID = re.compile(PATTERNS["uuid"])
_SHA = re.compile(PATTERNS["sha256"])
_TS = re.compile(PATTERNS["timestamp"])

# receipts/checkpoint.schema.json (pinned by test_KG_12_checkpoint_fields_are_the_contract_ones)
CHECKPOINT_FIELDS = (
    "checkpoint_version",
    "chain_scope",
    "count",
    "last_receipt_hash",
    "issued_at",
    "signature_key_id",
    "signature",
)
CHECKPOINT_EXCLUDE = ("signature",)
KEY_FIELDS = ("key_id", "public_key", "not_before", "not_after")
JWK_FIELDS = {"kty", "crv", "x", "kid"}

# ReceiptSigner.PUBLISHED_TEST_KEYS (#100): the SH-08 test key's public `x`, refused whatever key id names it.
PUBLISHED_TEST_PUBLIC_KEYS = frozenset({"gFfVY-M8Da002NL31BsC0ZJcow1wKOgcrNY7mTS620U"})

TEST_KEY_REFUSED = "TEST_KEY_REFUSED"
KEY_NOT_VALID_AT = "KEY_NOT_VALID_AT"
NOT_IN_KEY_LIST = "NOT_IN_KEY_LIST"


class KeyListError(ValueError):
    """The public-key list itself is unusable: a usage error, not a verdict about the chain."""


def _ts(v: Any) -> datetime | None:
    if not isinstance(v, str) or _TS.fullmatch(v) is None:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def b64url_strict(s: Any, nbytes: int) -> bytes | None:
    """Decode unpadded base64url of exactly `nbytes`, accepting only the one canonical spelling."""
    if not isinstance(s, str) or B64URL_RE.fullmatch(s) is None:
        return None
    if len(s) != (4 * nbytes + 2) // 3:
        return None
    try:
        raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except (binascii.Error, ValueError):
        return None
    if len(raw) != nbytes or base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != s:
        return None  # non-zero trailing bits decode, but don't re-encode to the same text
    return raw


class KeyList:
    """A validated receipts/public_keys.schema.json document."""

    def __init__(self, doc: Any, *, allow_test_keys: bool = False) -> None:
        # Top-level `$comment` / `x-*` annotations are the contract files' documentation convention (the vector and
        # example copies carry them; the example checker strips them). Any other extra member is refused.
        if isinstance(doc, dict):
            doc = {k: v for k, v in doc.items() if not (k == "$comment" or k.startswith("x-"))}
        if not isinstance(doc, dict) or set(doc) != {"key_list_version", "keys"}:
            raise KeyListError("key list must be exactly {key_list_version, keys}")
        if doc["key_list_version"] != "1.0":
            raise KeyListError('key_list_version must be "1.0"')
        keys = doc["keys"]
        if not isinstance(keys, list) or not keys:
            raise KeyListError("keys must be a non-empty array")
        self.allow_test_keys = allow_test_keys
        self.test_key_used = False  # set once a test key actually verified something
        self._keys: dict[str, tuple[bytes, datetime, datetime | None]] = {}
        self._test_x: set[str] = set()
        for i, k in enumerate(keys):
            if not isinstance(k, dict) or set(k) != set(KEY_FIELDS):
                raise KeyListError(f"keys[{i}] must be exactly {{{', '.join(KEY_FIELDS)}}}")
            kid = k["key_id"]
            if not isinstance(kid, str) or len(kid) > 64 or KEY_ID_RE.fullmatch(kid) is None:
                raise KeyListError(f"keys[{i}].key_id is not a receipt key id")
            if kid in self._keys:
                raise KeyListError(f"duplicate key_id {kid}")
            jwk = k["public_key"]
            if (
                not isinstance(jwk, dict)
                or not {"kty", "crv", "x"} <= set(jwk) <= JWK_FIELDS
                or jwk["kty"] != "OKP"
                or jwk["crv"] != "Ed25519"
                or ("kid" in jwk and jwk["kid"] != kid)
            ):
                raise KeyListError(f"keys[{i}].public_key must be an Ed25519 public JWK (no private member)")
            raw = b64url_strict(jwk["x"], 32)
            if raw is None:
                raise KeyListError(f"keys[{i}].public_key.x is not 32 bytes of canonical base64url")
            nb = _ts(k["not_before"])
            na = None if k["not_after"] is None else _ts(k["not_after"])
            if nb is None or (k["not_after"] is not None and na is None):
                raise KeyListError(f"keys[{i}] has an invalid validity window")
            if na is not None and na < nb:
                raise KeyListError(f"keys[{i}] not_after is before not_before")
            self._keys[kid] = (raw, nb, na)
            if jwk["x"] in PUBLISHED_TEST_PUBLIC_KEYS or "-test-" in kid:
                self._test_x.add(kid)

    def resolve(self, key_id: str, issued_at: str) -> tuple[bytes | None, str | None]:
        """(public key, None) if trusted for that instant, else (None, detail)."""
        is_test = "-test-" in key_id or key_id in self._test_x
        if is_test and not self.allow_test_keys:
            return None, TEST_KEY_REFUSED
        entry = self._keys.get(key_id)
        if entry is None:
            return None, NOT_IN_KEY_LIST
        raw, nb, na = entry
        at = _ts(issued_at)
        if at is None or at < nb or (na is not None and at > na):
            return None, KEY_NOT_VALID_AT
        if is_test:
            self.test_key_used = True
        return raw, None


def check_signature(keys: KeyList, key_id: Any, issued_at: Any, signed_text: str, signature: Any) -> dict[str, Any]:
    """{} if valid, else a partial verdict {reason, detail?}."""
    if not isinstance(key_id, str) or KEY_ID_RE.fullmatch(key_id) is None or not isinstance(issued_at, str):
        return {"reason": "MALFORMED"}
    pub, detail = keys.resolve(key_id, issued_at)
    if pub is None:
        return {"reason": "UNKNOWN_KEY", "detail": detail}
    sig = b64url_strict(signature, 64)
    if sig is None or not ed25519.verify(pub, signed_text.encode("utf-8"), sig):
        return {"reason": "BAD_SIGNATURE"}
    return {}


def checkpoint_well_formed(cp: Any) -> bool:
    if not isinstance(cp, dict) or set(cp) != set(CHECKPOINT_FIELDS):
        return False
    count = cp["count"]
    return (
        cp["checkpoint_version"] == "1.0"
        and isinstance(cp["chain_scope"], str)
        and _UUID.fullmatch(cp["chain_scope"]) is not None
        and isinstance(count, int)
        and not isinstance(count, bool)
        and count >= 1
        and isinstance(cp["last_receipt_hash"], str)
        and _SHA.fullmatch(cp["last_receipt_hash"]) is not None
        and _ts(cp["issued_at"]) is not None
        and isinstance(cp["signature_key_id"], str)
        and len(cp["signature_key_id"]) <= 64
        and KEY_ID_RE.fullmatch(cp["signature_key_id"]) is not None
        and isinstance(cp["signature"], str)
        and re.fullmatch(r"[A-Za-z0-9_-]{86}", cp["signature"]) is not None
    )


def checkpoint_hash(cp: dict[str, Any]) -> str:
    return sha256_ref(canonicalize({k: v for k, v in cp.items() if k not in CHECKPOINT_EXCLUDE}))


def verify_checkpoint(cp: Any, keys: KeyList, chain_hashes: list[str]) -> dict[str, Any]:
    """{} if the checkpoint is well formed, validly signed and reached by the chain, else a partial verdict.
    Order matches the SH-08 vectors: MALFORMED, then key/signature, then the chain comparison."""
    if not checkpoint_well_formed(cp):
        return {"reason": "MALFORMED"}
    try:
        h = checkpoint_hash(cp)
    except JcsError:
        return {"reason": "MALFORMED"}
    bad = check_signature(keys, cp["signature_key_id"], cp["issued_at"], h, cp["signature"])
    if bad:
        return bad
    if cp["count"] > len(chain_hashes):
        return {"reason": "TRUNCATED"}
    if chain_hashes[cp["count"] - 1] != cp["last_receipt_hash"]:
        return {"reason": "CHECKPOINT_MISMATCH"}
    return {}


def anchor_bytes(cp: dict[str, Any]) -> bytes:
    """The exact content CheckpointWriter writes to `<anchor dir>/<run_id>/<count>.json`: JCS + newline, UTF-8."""
    return (canonicalize(cp) + "\n").encode("utf-8")
