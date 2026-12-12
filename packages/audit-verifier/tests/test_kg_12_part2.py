"""KG-12 part 2 (§12, REQ-009, T-SEC-05, SEC-09, ADR-018): the independent verifier checks Ed25519 receipt and
checkpoint signatures against a pinned key list only, refuses the published TEST key outside tests, detects a chain
that doesn't reach its signed checkpoint (TRUNCATED / CHECKPOINT_MISMATCH), checks the git-committed anchor digest,
and still reports what it can't detect.

Vectors: tests/vectors/{signatures,public_keys}.json are copies of the SH-08 part 2 vectors from OM-14 (#100,
b6432b7) until #100 lands on main; test_KG_12_part2_vectors_match_the_contract_copy then pins them. The copy drops the
SH-08 private seed (gitleaks-allowlisted only at the contract path, ADR-018); checkpoints the tests need beyond the
vectors are signed with a second key derived at runtime (`sl-receipt-test-v9`), never committed."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from sl_audit import ed25519
from sl_audit.__main__ import main
from sl_audit.signed import (
    CHECKPOINT_EXCLUDE,
    CHECKPOINT_FIELDS,
    KEY_FIELDS,
    KEY_NOT_VALID_AT,
    NOT_IN_KEY_LIST,
    TEST_KEY_REFUSED,
    KeyList,
    KeyListError,
    anchor_bytes,
    b64url_strict,
    check_signature,
    checkpoint_hash,
)
from sl_audit.verify import (
    AFTER_LAST_CHECKPOINT,
    ANCHOR_MISMATCH,
    ANCHOR_MISSING,
    ANCHOR_NOT_IN_EXPORT,
    NO_CHECKPOINT_YET,
    NOT_ANCHORED,
    RUN_ID_MISMATCH,
    RUN_NOT_BOUND,
    UNSIGNED_IN_SIGNED_CHAIN,
    UsageError,
    verify,
)

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent / "vectors"
CONTRACT_VECTORS = ROOT / "packages/contracts/test-vectors/receipts"
SIGS = json.loads((HERE / "signatures.json").read_text())
KEYS_DOC = json.loads((HERE / "public_keys.json").read_text())
CHAIN = json.loads((CONTRACT_VECTORS / "chain.json").read_text())
GOOD = [e["receipt"] for e in CHAIN["receipts"]]
LOCAL_SEED = hashlib.sha256(b"KG-12 local test key; not the SH-08 key, never used outside tests").digest()
LOCAL_KID = "sl-receipt-test-v9"
CP = SIGS["checkpoint"]["checkpoint"]
RUN = CP["chain_scope"]


def _b64(raw: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _pub(seed: bytes) -> bytes:
    h = hashlib.sha512(seed).digest()
    a = (int.from_bytes(h[:32], "little") & ((1 << 254) - 8)) | (1 << 254)
    return ed25519._encode(ed25519._mul(a, ed25519.BASE))


def _sign(message: bytes, seed: bytes = LOCAL_SEED) -> str:
    """RFC 8032 §5.1.6 signing, test-only (checked against RFC 8032 TEST 1 below)."""
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    pub = ed25519._encode(ed25519._mul(a, ed25519.BASE))
    r = int.from_bytes(hashlib.sha512(h[32:] + message).digest(), "little") % ed25519.L
    big_r = ed25519._encode(ed25519._mul(r, ed25519.BASE))
    k = int.from_bytes(hashlib.sha512(big_r + pub + message).digest(), "little") % ed25519.L
    s = (r + k * a) % ed25519.L
    return _b64(big_r + s.to_bytes(32, "little"))


_both = copy.deepcopy(KEYS_DOC)
_both["keys"].append(
    {
        "key_id": LOCAL_KID,
        "public_key": {"kty": "OKP", "crv": "Ed25519", "x": _b64(_pub(LOCAL_SEED))},
        "not_before": "2026-01-01T00:00:00Z",
        "not_after": None,
    }
)
TEST_KEY = KeyList(_both, allow_test_keys=True)


def _signed_cp(**over: Any) -> dict[str, Any]:
    cp = {k: v for k, v in CP.items() if k != "signature"} | {"signature_key_id": LOCAL_KID} | over
    cp["signature"] = _sign(checkpoint_hash(cp).encode())
    return cp


def _cps(*items: dict[str, Any]) -> dict[str, Any]:
    return {"run_id": RUN, "items": list(items)}


def _signed_chain() -> list[dict[str, Any]]:
    out = copy.deepcopy(GOOD)
    for r, s in zip(out, SIGS["receipt_signatures"], strict=True):
        assert r["receipt_hash"] == s["receipt_hash"]
        r["signature_key_id"], r["signature"] = "sl-receipt-test-v1", s["signature"]
    return out


def _keys(
    key_id: str = "sl-receipt-prod-v1",
    nb: str = "2026-01-01T00:00:00Z",
    na: str | None = None,
    *,
    allow: bool = True,
) -> KeyList:
    """The SH-08 test key under another key id. Its public `x` is the published test key, so this needs allow=True
    to be trusted at all (review #135 item 3)."""
    doc = copy.deepcopy(KEYS_DOC)
    k = doc["keys"][0]
    k["key_id"], k["not_before"], k["not_after"] = key_id, nb, na
    k["public_key"].pop("kid", None)
    return KeyList(doc, allow_test_keys=allow)


# ---- Ed25519 (stdlib, RFC 8032) ---------------------------------------------------------------------------------

RFC8032 = [  # §7.1 TEST 1 and TEST 2: (public key, message, signature)
    (
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f059"
        "5bbe24655141438e7a100b",
    ),
    (
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4"
        "302aeeb00d291612bb0c00",
    ),
]


@pytest.mark.parametrize(("pk", "msg", "sig"), RFC8032)
def test_KG_12_ed25519_rfc8032_vectors(pk: str, msg: str, sig: str) -> None:
    pub, m, s = bytes.fromhex(pk), bytes.fromhex(msg), bytes.fromhex(sig)
    assert ed25519.verify(pub, m, s)
    assert not ed25519.verify(pub, m + b"\x00", s)
    flipped = bytearray(s)
    flipped[10] ^= 1
    assert not ed25519.verify(pub, m, bytes(flipped))


def test_KG_12_ed25519_rejects_malleable_s_and_noncanonical_points() -> None:
    pk, msg, sig = (bytes.fromhex(x) for x in RFC8032[1])
    s = int.from_bytes(sig[32:], "little")
    assert not ed25519.verify(pk, msg, sig[:32] + (s + ed25519.L).to_bytes(32, "little"))  # S >= L
    noncanonical_y = (ed25519.P + 1).to_bytes(32, "little")  # y >= p
    assert not ed25519.verify(noncanonical_y, msg, sig)
    assert not ed25519.verify(pk, msg, noncanonical_y + sig[32:])
    assert not ed25519.verify(pk[:31], msg, sig)
    assert not ed25519.verify(pk, msg, sig[:63])


def test_KG_12_ed25519_agrees_with_an_independent_implementation() -> None:
    crypto = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    for i in range(25):
        key = crypto.Ed25519PrivateKey.generate()
        pub = key.public_key().public_bytes_raw()
        msg = hashlib.sha256(bytes([i])).digest()[: i % 32]
        sig = key.sign(msg)
        assert ed25519.verify(pub, msg, sig)
        bad = bytearray(sig)
        bad[i % 64] ^= 0x80
        assert not ed25519.verify(pub, msg, bytes(bad))


def test_KG_12_test_signer_is_rfc8032() -> None:
    """The tests' signer reproduces RFC 8032 §7.1 TEST 1 (published secret), so locally signed checkpoints are real
    Ed25519 signatures, and the verifier accepts them."""
    rfc_secret = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    assert _pub(rfc_secret).hex() == RFC8032[0][0]
    raw = b64url_strict(_sign(b"", rfc_secret), 64)
    assert raw is not None and raw.hex() == RFC8032[0][2]


# ---- vectors and contract pins ----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["signatures.json", "public_keys.json"])
def test_KG_12_part2_vectors_match_the_contract_copy(name: str) -> None:
    contract = CONTRACT_VECTORS / name
    if not contract.exists():
        pytest.skip(f"{name} lands with OM-14 (#100); the local copy is pinned to #100 at b6432b7")
    ours, theirs = json.loads((HERE / name).read_text()), json.loads(contract.read_text())
    ours.pop("$comment_kg12", None)
    theirs.get("test_key", {}).pop("private_seed_b64url", None)  # the copy drops the seed (see module docstring)
    assert ours == theirs


def test_KG_12_verdicts_are_the_vectors_closed_set() -> None:
    assert SIGS["verdicts"] == [
        "ok",
        "MALFORMED",
        "UNKNOWN_KEY",
        "BAD_SIGNATURE",
        "HASH_MISMATCH",
        "LINK_BROKEN",
        "CHECKPOINT_MISMATCH",
        "TRUNCATED",
    ]


def test_KG_12_checkpoint_and_key_fields_are_the_contract_ones() -> None:
    cp_schema = ROOT / "packages/contracts/receipts/checkpoint.schema.json"
    key_schema = ROOT / "packages/contracts/receipts/public_keys.schema.json"
    if not cp_schema.exists() or not key_schema.exists():
        pytest.skip("checkpoint/public_keys schemas land with OM-14 (#100)")
    cps = json.loads(cp_schema.read_text())
    assert sorted(cps["required"]) == sorted(CHECKPOINT_FIELDS) == sorted(cps["properties"])
    assert cps["x-checkpoint-hash"]["exclude"] == list(CHECKPOINT_EXCLUDE)
    keys = json.loads(key_schema.read_text())["$defs"]["key"]
    assert sorted(keys["required"]) == sorted(KEY_FIELDS) == sorted(keys["properties"])


def test_KG_12_checkpoint_hash_matches_vector() -> None:
    assert checkpoint_hash(CP) == SIGS["checkpoint"]["checkpoint_hash"]


@pytest.mark.parametrize(
    "case", SIGS["receipt_signature_tamper"], ids=[c["name"] for c in SIGS["receipt_signature_tamper"]]
)
def test_KG_12_receipt_signature_tamper_vectors(case: dict[str, Any]) -> None:
    got = check_signature(
        TEST_KEY, case["signature_key_id"], GOOD[0]["issued_at"], case["receipt_hash"], case["signature"]
    )
    assert (got.get("reason") or "ok") == case["expect"]


@pytest.mark.parametrize("case", SIGS["tamper"], ids=[c["name"] for c in SIGS["tamper"]])
def test_KG_12_checkpoint_tamper_vectors(case: dict[str, Any]) -> None:
    chain = {"full": GOOD, "first4": GOOD[:4]}[case["chain"]]
    v = verify(chain, keys=TEST_KEY, checkpoints=_cps(case["checkpoint"]))
    assert (v["ok"] and "ok") or v["reason"] == case["expect"]
    if case["expect"] != "ok":
        assert v["ok"] is False and v["reason"] == case["expect"] and v["checkpoint_index"] == 0


# ---- keys ---------------------------------------------------------------------------------------------------------


def test_KG_12_test_key_refused_unless_allowed() -> None:
    v = verify(GOOD, keys=KeyList(KEYS_DOC), checkpoints=_cps(CP))
    assert v == {"ok": False, "reason": "UNKNOWN_KEY", "detail": TEST_KEY_REFUSED, "checkpoint_index": 0}
    assert verify(GOOD, keys=TEST_KEY, checkpoints=_cps(CP))["ok"] is True


def test_KG_12_published_test_key_is_refused_by_public_key_under_any_key_id() -> None:
    """Review #135 item 3: ReceiptSigner refuses the SH-08 key by its `x`, so a key list mapping a production-looking
    key id to that `x` must not make forgeable signatures trusted."""
    rh, sig, at = GOOD[0]["receipt_hash"], SIGS["receipt_signatures"][0]["signature"], GOOD[0]["issued_at"]
    renamed = _keys("sl-receipt-local-v1", allow=False)
    assert check_signature(renamed, "sl-receipt-local-v1", at, rh, sig) == {
        "reason": "UNKNOWN_KEY",
        "detail": TEST_KEY_REFUSED,
    }
    allowed = _keys("sl-receipt-local-v1")
    assert check_signature(allowed, "sl-receipt-local-v1", at, rh, sig) == {} and allowed.test_key_used


def test_KG_12_key_window_is_checked_against_issued_at() -> None:
    rh, sig, at = GOOD[0]["receipt_hash"], SIGS["receipt_signatures"][0]["signature"], GOOD[0]["issued_at"]
    assert check_signature(_keys(), "sl-receipt-prod-v1", at, rh, sig) == {}
    late = _keys(nb="2026-11-01T00:00:00Z")
    assert check_signature(late, "sl-receipt-prod-v1", at, rh, sig) == {
        "reason": "UNKNOWN_KEY",
        "detail": KEY_NOT_VALID_AT,
    }
    expired = _keys(na="2026-10-01T00:00:00Z")
    assert check_signature(expired, "sl-receipt-prod-v1", at, rh, sig)["detail"] == KEY_NOT_VALID_AT
    edge = _keys(na=at)  # the window is inclusive at both ends
    assert check_signature(edge, "sl-receipt-prod-v1", at, rh, sig) == {}
    assert check_signature(_keys(), "sl-receipt-prod-v2", at, rh, sig)["detail"] == NOT_IN_KEY_LIST


def test_KG_12_key_id_never_comes_from_the_receipt() -> None:
    """A receipt naming a key the list doesn't have is UNKNOWN_KEY even if its signature verifies under that key."""
    chain = _signed_chain()
    for r in chain:
        r["signature_key_id"] = "sl-receipt-attacker-v1"
    assert verify(chain, keys=_keys())["reason"] == "UNKNOWN_KEY"


@pytest.mark.parametrize(
    ("mutate", "why"),
    [
        (lambda d: d["keys"][0]["public_key"].__setitem__("d", "AAAA"), "private member"),
        (lambda d: d["keys"][0]["public_key"].__setitem__("x", "short"), "bad x"),
        (lambda d: d["keys"][0]["public_key"].__setitem__("crv", "X25519"), "wrong curve"),
        (lambda d: d["keys"][0]["public_key"].__setitem__("kid", "sl-receipt-other-v1"), "kid != key_id"),
        (lambda d: d["keys"].append(copy.deepcopy(d["keys"][0])), "duplicate key_id"),
        (lambda d: d["keys"][0].__setitem__("not_after", "2025-01-01T00:00:00Z"), "window reversed"),
        (lambda d: d["keys"][0].__setitem__("extra", 1), "unknown member"),
        (lambda d: d.__setitem__("key_list_version", "2.0"), "version"),
        (lambda d: d.__setitem__("keys", []), "empty"),
        (lambda d: d["keys"][0].__setitem__("key_id", "receipt-key"), "key id pattern"),
    ],
)
def test_KG_12_unusable_key_list_is_refused(mutate: Any, why: str) -> None:
    doc = copy.deepcopy(KEYS_DOC)
    mutate(doc)
    with pytest.raises(KeyListError):
        KeyList(doc, allow_test_keys=True)


def test_KG_12_base64url_has_one_canonical_spelling() -> None:
    good = SIGS["receipt_signatures"][0]["signature"]
    assert b64url_strict(good, 64) is not None
    assert b64url_strict(good + "==", 64) is None
    assert b64url_strict(good[:-1] + "+", 64) is None
    last = good[-1]
    alt = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    other = alt[alt.index(last) ^ 1]
    assert b64url_strict(good[:-1] + other, 64) is None  # flips a trailing pad bit only


# ---- receipt signatures in a chain --------------------------------------------------------------------------------


def test_KG_12_signed_chain_verifies_with_keys() -> None:
    v = verify(_signed_chain(), keys=TEST_KEY)
    assert v == {
        "ok": True,
        "verified": "chain_only",
        "limitation": "undetectable_without_checkpoint",
        "signatures": "verified",
    }


def test_KG_12_forged_receipt_signature_names_its_index() -> None:
    chain = _signed_chain()
    chain[3]["signature"] = chain[2]["signature"]
    assert verify(chain, keys=TEST_KEY) == {"ok": False, "reason": "BAD_SIGNATURE", "index": 3}


def test_KG_12_signature_without_key_id_is_malformed() -> None:
    chain = _signed_chain()
    del chain[1]["signature_key_id"]
    assert verify(chain, keys=TEST_KEY) == {"ok": False, "reason": "MALFORMED", "index": 1}


def test_KG_12_signed_chain_without_keys_stays_unverified_unless_chain_only() -> None:
    assert verify(_signed_chain())["reason"] == "UNVERIFIED_SIGNATURES"
    assert verify(_signed_chain(), chain_only=True)["signatures"] == "not_checked"


def test_KG_12_a_partly_signed_chain_is_malformed() -> None:
    """Review #135 item 2: sign-each is ledger-wide, so some signed and some unsigned receipts means signatures were
    stripped (they sit outside receipt_hash). That must not still read as signatures: verified."""
    chain = _signed_chain()
    del chain[4]["signature"], chain[4]["signature_key_id"]  # e.g. a rewritten, re-hashed tail with its sigs dropped
    expected = {"ok": False, "reason": "MALFORMED", "detail": UNSIGNED_IN_SIGNED_CHAIN, "index": 4}
    assert verify(chain, keys=TEST_KEY) == expected
    cp4 = _signed_cp(count=4, last_receipt_hash=GOOD[3]["receipt_hash"])
    assert verify(chain, keys=TEST_KEY, checkpoints=_cps(cp4)) == expected
    assert verify(chain, chain_only=True) == expected
    assert verify(GOOD, keys=TEST_KEY)["ok"] is True  # a chain with no signature at all is still fine (sign-each off)


def test_KG_12_tampering_is_reported_before_signatures() -> None:
    chain = _signed_chain()
    chain[2]["decision"] = "ALLOW" if chain[2]["decision"] != "ALLOW" else "DENY"
    assert verify(chain, keys=TEST_KEY)["reason"] == "HASH_MISMATCH"


# ---- checkpoints and anchor ---------------------------------------------------------------------------------------


def test_KG_12_anchor_bytes_are_what_the_ledger_writes() -> None:
    """CheckpointWriter (#100) writes <dir>/<run_id>/<count>.json = CanonicalJson.canonicalize(cp) + "\n"."""
    expected = json.dumps(CP, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"  # JCS for this data
    assert anchor_bytes(CP) == expected.encode("utf-8")


def test_KG_12_full_coverage_anchored_has_no_limitation() -> None:
    cps = _cps(CP)
    v = verify(GOOD, keys=TEST_KEY, checkpoints=cps, anchors={5: anchor_bytes(CP)}, run_id=RUN)
    assert v == {
        "ok": True,
        "verified": "checkpointed",
        "checkpointed_receipts": 5,
        "anchored": True,
        "limitations": [],
    }


def test_KG_12_unanchored_checkpoint_reports_the_a4_limitation() -> None:
    v = verify(GOOD, keys=TEST_KEY, checkpoints=_cps(CP))
    assert v["limitations"] == [NOT_ANCHORED, RUN_NOT_BOUND] and v["anchored"] is False


def test_KG_12_anchor_checks_the_ledger_written_file_not_the_export() -> None:
    """Review #135 item 1: an A4 attacker re-signs the DB before the export; the export is then self-consistent,
    but the anchor file written at commit time still holds the original checkpoint."""
    resigned = _signed_cp()  # a validly signed checkpoint that differs from the one the ledger anchored
    original = _signed_cp(issued_at="2026-10-01T00:00:00.000Z")
    v = verify(GOOD, keys=TEST_KEY, checkpoints=_cps(resigned), anchors={5: anchor_bytes(original)})
    assert v == {"ok": False, "reason": "CHECKPOINT_MISMATCH", "detail": ANCHOR_MISMATCH, "checkpoint_index": 0}
    cp2 = _signed_cp(count=2, last_receipt_hash=GOOD[1]["receipt_hash"])
    v = verify(GOOD, keys=TEST_KEY, checkpoints=_cps(cp2, CP), anchors={2: anchor_bytes(cp2), 5: None})
    assert v == {"ok": False, "reason": "CHECKPOINT_MISMATCH", "detail": ANCHOR_MISSING, "checkpoint_index": 1}
    v = verify(GOOD, keys=TEST_KEY, checkpoints=_cps(cp2, CP), anchors={2: anchor_bytes(cp2)})
    assert v["detail"] == ANCHOR_MISSING
    assert anchor_bytes(CP)[:-1] != anchor_bytes(CP)  # the trailing newline is part of the file
    v = verify(GOOD, keys=TEST_KEY, checkpoints=_cps(CP), anchors={5: anchor_bytes(CP)[:-1]})
    assert v["detail"] == ANCHOR_MISMATCH


def test_KG_12_an_anchor_the_export_dropped_is_truncation() -> None:
    """Re-review #135 (A3, DB superuser without the signing key): the ledger anchored checkpoints 2 and 5; the
    attacker deletes receipts 3-5 and the count-5 checkpoint row, then exports. The anchor directory is the source of
    truth, so the left-out anchor 5 is TRUNCATED, not a clean `checkpointed` at 2."""
    cp2 = _signed_cp(count=2, last_receipt_hash=GOOD[1]["receipt_hash"])
    anchors = {2: anchor_bytes(cp2), 5: anchor_bytes(CP)}
    v = verify(GOOD[:2], keys=TEST_KEY, checkpoints=_cps(cp2), anchors=anchors)
    assert v == {"ok": False, "reason": "TRUNCATED", "detail": ANCHOR_NOT_IN_EXPORT, "anchored_count": 5}
    # the full chain with only checkpoint 2 exported: anchor 5 is still missing from the export
    assert verify(GOOD, keys=TEST_KEY, checkpoints=_cps(cp2), anchors=anchors)["detail"] == ANCHOR_NOT_IN_EXPORT
    # an empty export with anchors on disk ignores nothing
    empty = {"run_id": RUN, "items": []}
    assert verify(GOOD[:2], keys=TEST_KEY, checkpoints=empty, anchors={2: anchor_bytes(cp2)}) == {
        "ok": False,
        "reason": "TRUNCATED",
        "detail": ANCHOR_NOT_IN_EXPORT,
        "anchored_count": 2,
    }
    # everything anchored is exported and matches: clean
    ok = verify(GOOD, keys=TEST_KEY, checkpoints=_cps(cp2, CP), anchors=anchors)
    assert ok["ok"] and ok["checkpointed_receipts"] == 5


def test_KG_12_cli_reads_every_anchor_in_the_run_directory(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cp2 = _signed_cp(count=2, last_receipt_hash=GOOD[1]["receipt_hash"])
    r, k, c = _files(tmp_path, GOOD[:2], _cps(cp2))
    a = _anchor_dir(tmp_path, cp2, CP)
    (a / RUN / "notes.txt").write_text("not an anchor")  # other names are ignored
    code = main([str(r), "--keys", str(k), "--checkpoints", str(c), "--anchor-dir", str(a), "--allow-test-key"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["reason"] == "TRUNCATED" and out["detail"] == ANCHOR_NOT_IN_EXPORT
    assert out["anchored_count"] == 5
    empty = tmp_path / "empty.checkpoints.json"
    empty.write_text(json.dumps({"run_id": RUN, "items": []}))
    assert (
        main([str(r), "--keys", str(k), "--checkpoints", str(empty), "--anchor-dir", str(a), "--allow-test-key"]) == 1
    )
    assert json.loads(capsys.readouterr().out)["detail"] == ANCHOR_NOT_IN_EXPORT


def test_KG_12_run_id_binds_the_export() -> None:
    """Review #135 nit: without --run-id another run's valid export verifies, so a given run_id must match."""
    other = "5e000901-0000-4000-8000-000000000999"
    assert verify(GOOD, keys=TEST_KEY, checkpoints=_cps(CP), run_id=other) == {
        "ok": False,
        "reason": "MALFORMED",
        "detail": RUN_ID_MISMATCH,
    }
    v = verify(GOOD, keys=TEST_KEY, checkpoints=_cps(CP), run_id=RUN)
    assert v["ok"] and RUN_NOT_BOUND not in v["limitations"]


def test_KG_12_an_empty_checkpoint_export_is_chain_only() -> None:
    """Review #135 nit: the schema has no minItems, and a run under 50 receipts exports {items: []}."""
    v = verify(GOOD, keys=TEST_KEY, checkpoints={"run_id": RUN, "items": []}, run_id=RUN)
    assert v == {
        "ok": True,
        "verified": "chain_only",
        "limitation": "undetectable_without_checkpoint",
        "limitations": [NO_CHECKPOINT_YET],
    }


def test_KG_12_receipts_after_the_last_checkpoint_are_a_limitation() -> None:
    cp4 = _signed_cp(count=4, last_receipt_hash=GOOD[3]["receipt_hash"])
    v = verify(GOOD, keys=TEST_KEY, checkpoints=_cps(cp4))
    assert v["ok"] and v["checkpointed_receipts"] == 4 and AFTER_LAST_CHECKPOINT in v["limitations"]


def test_KG_12_a_removed_denial_before_the_checkpoint_is_detected() -> None:
    """Missing-denial detection: a receipted DENY removed from inside the chain breaks the link; removed from the
    end, the checkpoint shows the truncation."""
    deny = next(i for i, r in enumerate(GOOD) if r["decision"] == "DENY")
    without = GOOD[:deny] + GOOD[deny + 1 :]
    if deny < len(GOOD) - 1:
        assert verify(without, keys=TEST_KEY, checkpoints=_cps(CP))["reason"] == "LINK_BROKEN"
    assert verify(GOOD[:-1], keys=TEST_KEY, checkpoints=_cps(CP))["reason"] == "TRUNCATED"


def test_KG_12_multiple_checkpoints_must_increase_and_share_the_run() -> None:
    cp2 = _signed_cp(count=2, last_receipt_hash=GOOD[1]["receipt_hash"])
    assert verify(GOOD, keys=TEST_KEY, checkpoints=_cps(cp2, CP))["checkpointed_receipts"] == 5
    assert verify(GOOD, keys=TEST_KEY, checkpoints=_cps(CP, cp2)) == {
        "ok": False,
        "reason": "MALFORMED",
        "checkpoint_index": 1,
    }
    other = _signed_cp(chain_scope="5e000901-0000-4000-8000-000000000999")
    assert verify(GOOD, keys=TEST_KEY, checkpoints=_cps(other))["reason"] == "MALFORMED"
    assert verify(GOOD, keys=TEST_KEY, checkpoints={"run_id": "nope", "items": []})["reason"] == "MALFORMED"


@pytest.mark.parametrize(
    "bad",
    [
        {"count": True},
        {"count": 0},
        {"checkpoint_version": "2.0"},
        {"issued_at": "2026-02-30T25:00:00Z"},
        {"chain_scope": "not-a-uuid"},
        {"extra": 1},
    ],
)
def test_KG_12_malformed_checkpoint(bad: dict[str, Any]) -> None:
    cp = CP | bad
    assert verify(GOOD, keys=TEST_KEY, checkpoints=_cps(cp))["reason"] == "MALFORMED"


def test_KG_12_usage_errors() -> None:
    with pytest.raises(UsageError):
        verify(GOOD, checkpoints=_cps(CP))
    with pytest.raises(UsageError):
        verify(GOOD, keys=TEST_KEY, anchors={5: b""})
    with pytest.raises(UsageError):
        verify(GOOD, keys=TEST_KEY, run_id=RUN)
    with pytest.raises(UsageError):
        verify(GOOD, keys=TEST_KEY, checkpoints=_cps(CP), run_id="not-a-uuid")


# ---- CLI ------------------------------------------------------------------------------------------------------------


def _files(tmp_path: Path, receipts: Any, cps: Any = None) -> tuple[Path, Path, Path]:
    r, k, c = tmp_path / "r.json", tmp_path / "keys.json", tmp_path / "r.checkpoints.json"
    r.write_text(json.dumps(receipts))
    k.write_text(json.dumps(KEYS_DOC))
    c.write_text(json.dumps(cps if cps is not None else _cps(CP)))
    return r, k, c


def _anchor_dir(tmp_path: Path, *cps: dict[str, Any]) -> Path:
    d = tmp_path / "anchors"
    (d / RUN).mkdir(parents=True)
    for cp in cps:
        (d / RUN / f"{cp['count']}.json").write_bytes(anchor_bytes(cp))
    return d


def test_KG_12_cli_checkpointed_and_anchored(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r, k, c = _files(tmp_path, GOOD)
    a = _anchor_dir(tmp_path, CP)
    args = [str(r), "--keys", str(k), "--checkpoints", str(c), "--anchor-dir", str(a), "--run-id", RUN]
    code = main([*args, "--allow-test-key"])
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["verified"] == "checkpointed" and out["anchored"] is True and out["limitations"] == []
    assert "TEST key" in out["claim"] and "verified" not in out["claim"].lower().split()
    assert "only if those anchor files were committed" in out["claim"] and "checkpoint_file_sha256" not in out


def test_KG_12_cli_missing_anchor_file_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r, k, c = _files(tmp_path, GOOD)
    a = _anchor_dir(tmp_path)  # run directory exists, 5.json doesn't
    assert main([str(r), "--keys", str(k), "--checkpoints", str(c), "--anchor-dir", str(a), "--allow-test-key"]) == 1
    assert json.loads(capsys.readouterr().out)["detail"] == ANCHOR_MISSING


def test_KG_12_cli_test_key_claim_only_when_a_test_key_was_used(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r, k, _ = _files(tmp_path, GOOD)  # unsigned chain, no checkpoints: no key verifies anything
    assert main([str(r), "--keys", str(k), "--allow-test-key"]) == 0
    assert "TEST key" not in json.loads(capsys.readouterr().out)["claim"]


def test_KG_12_cli_run_id_mismatch_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r, k, c = _files(tmp_path, GOOD)
    other = "5e000901-0000-4000-8000-000000000999"
    assert main([str(r), "--keys", str(k), "--checkpoints", str(c), "--run-id", other, "--allow-test-key"]) == 1
    assert json.loads(capsys.readouterr().out)["detail"] == RUN_ID_MISMATCH


def test_KG_12_cli_refuses_the_test_key_by_default(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r, k, c = _files(tmp_path, GOOD)
    assert main([str(r), "--keys", str(k), "--checkpoints", str(c)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["reason"] == "UNKNOWN_KEY" and out["detail"] == TEST_KEY_REFUSED


def test_KG_12_cli_truncated_chain_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r, k, c = _files(tmp_path, GOOD[:4])
    assert main([str(r), "--keys", str(k), "--checkpoints", str(c), "--allow-test-key"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "TRUNCATED"


def test_KG_12_cli_usage_errors_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r, k, c = _files(tmp_path, GOOD)
    assert main([str(r), "--checkpoints", str(c)]) == 2
    assert main([str(r), "--keys", str(k), "--checkpoints", str(c), "--run-id", "abc"]) == 2
    assert main([str(r), "--keys", str(k), "--anchor-dir", str(tmp_path)]) == 2
    assert main([str(r), "--keys", str(k), "--run-id", RUN]) == 2
    not_json = tmp_path / "not_json.json"
    not_json.write_text("{nope")
    assert main([str(r), "--keys", str(not_json)]) == 2  # review #135 nit: an unusable key list, not MALFORMED receipts
    assert "unusable key list" in capsys.readouterr().err
    bad = tmp_path / "bad_keys.json"
    doc = copy.deepcopy(KEYS_DOC)
    doc["keys"][0]["public_key"]["d"] = "x"
    bad.write_text(json.dumps(doc))
    assert main([str(r), "--keys", str(bad)]) == 2
    capsys.readouterr()


def test_KG_12_cli_anchor_mismatch_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r, k, c = _files(tmp_path, GOOD)
    a = _anchor_dir(tmp_path, _signed_cp(issued_at="2026-10-01T00:00:00.000Z"))
    code = main([str(r), "--keys", str(k), "--checkpoints", str(c), "--anchor-dir", str(a), "--allow-test-key"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["reason"] == "CHECKPOINT_MISMATCH" and out["detail"] == ANCHOR_MISMATCH
