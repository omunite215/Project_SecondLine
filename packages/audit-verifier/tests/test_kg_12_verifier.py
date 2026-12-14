"""KG-12 (§12, REQ-009, T-SEC-05, SEC-09, ADR-012 ADR-018): an independent verifier recomputes receipt hashes and
chain links from the SH-08 contract alone and reports tampering with the closed verdict set. A chain without an
external checkpoint can't show a dropped tail, and the verifier says so instead of claiming "verified"."""

from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sl_audit import chain as chain_mod
from sl_audit import jcs
from sl_audit.__main__ import DENIALS_NOT_CHECKED_CLAIM
from sl_audit.chain import CLAIM, EXCLUDE, LIMITATION, receipt_hash, verify_chain

ROOT = Path(__file__).resolve().parents[3]
VECTORS = ROOT / "packages/contracts/test-vectors/receipts"
JCS = json.loads((VECTORS / "jcs.json").read_text())
CHAIN = json.loads((VECTORS / "chain.json").read_text())
GOOD = [entry["receipt"] for entry in CHAIN["receipts"]]


@pytest.mark.parametrize("case", JCS["cases"], ids=[c["name"] for c in JCS["cases"]])
def test_KG_12_jcs_matches_sh08_vectors(case: dict) -> None:
    out = jcs.canonicalize_text(case["input"])
    assert out == case["canonical"]
    assert jcs.sha256_ref(out) == case["sha256"]


@pytest.mark.parametrize("case", JCS["must_reject"], ids=[c["name"] for c in JCS["must_reject"]])
def test_KG_12_jcs_rejects_what_sh08_rejects(case: dict) -> None:
    with pytest.raises(jcs.JcsError):
        jcs.canonicalize_text(case["input"])


def test_KG_12_exclude_set_is_the_contract_one() -> None:
    schema = json.loads((ROOT / "packages/contracts/receipts/decision_receipt.schema.json").read_text())
    assert schema["x-receipt-hash"]["exclude"] == list(EXCLUDE) == CHAIN["x-receipt-hash"]["exclude"]


@pytest.mark.parametrize("i", range(len(CHAIN["receipts"])))
def test_KG_12_receipt_hash_and_canonical_form_match_vectors(i: int) -> None:
    entry = CHAIN["receipts"][i]
    hashed_view = {k: v for k, v in entry["receipt"].items() if k not in EXCLUDE}
    assert jcs.canonicalize(hashed_view) == entry["canonical"]
    assert receipt_hash(entry["receipt"]) == entry["receipt"]["receipt_hash"]


def test_KG_12_intact_chain_is_ok_with_the_limitation() -> None:
    v = verify_chain(GOOD)
    assert v == {"ok": True, "verified": "chain_only", "limitation": LIMITATION}


@pytest.mark.parametrize("case", CHAIN["tamper"], ids=[c["name"] for c in CHAIN["tamper"]])
def test_KG_12_tamper_vectors_give_the_expected_verdict(case: dict) -> None:
    # the shared SH-08 vector fixes the verdict; the only key this verifier adds is `verified: chain_only` on ok
    v = verify_chain(case["receipts"])
    assert {k: v[k] for k in case["expect"] if k in v} == case["expect"]
    assert set(v) - set(case["expect"]) == ({"verified"} if case["expect"]["ok"] else set())


# ---- properties beyond the fixed vectors: any edit, removal or reorder is caught --------------------------
# Every field is typed (review #91), so an edit swaps in another *valid* value of the same kind; an invalid value is
# MALFORMED, tested below. previous_receipt_hash has its own test.
EDITABLE = sorted({k for r in GOOD for k in r if k not in EXCLUDE} - {"previous_receipt_hash", "receipt_version"})


def _valid_other(field: str, old: str, n: int) -> str:
    spec = chain_mod.FIELDS[field]
    if spec[0] == "enum":
        others = [v for v in spec[1] if v != old]
        return others[n % len(others)]
    if spec == chain_mod.UUID:
        return str(uuid.UUID(int=n + 1))
    if spec == chain_mod.SHA256:
        return "sha256:" + hashlib.sha256(f"{old}{n}".encode()).hexdigest()
    if spec == chain_mod.TIMESTAMP:
        return f"2027-01-{1 + n % 28:02d}T00:00:{n % 60:02d}Z"
    raise AssertionError(field)


@settings(max_examples=200, deadline=None)
@given(i=st.integers(0, len(GOOD) - 1), field=st.sampled_from(EDITABLE), n=st.integers(0, 10**6))
def test_KG_12_any_field_edit_without_rehash_is_a_hash_mismatch(i: int, field: str, n: int) -> None:
    chain = copy.deepcopy(GOOD)
    if field not in chain[i] or field == "receipt_hash":
        return
    chain[i][field] = _valid_other(field, chain[i][field], n)
    assert verify_chain(chain) == {"ok": False, "reason": "HASH_MISMATCH", "index": i}


@settings(max_examples=200, deadline=None)
@given(i=st.integers(0, len(GOOD) - 2), field=st.sampled_from(EDITABLE), n=st.integers(0, 10**6))
def test_KG_12_an_edit_rehashed_in_place_breaks_the_next_link(i: int, field: str, n: int) -> None:
    chain = copy.deepcopy(GOOD)
    if field not in chain[i] or field == "receipt_hash":
        return
    chain[i][field] = _valid_other(field, chain[i][field], n)
    chain[i]["receipt_hash"] = receipt_hash(chain[i])
    assert verify_chain(chain) == {"ok": False, "reason": "LINK_BROKEN", "index": i + 1}


@settings(max_examples=50, deadline=None)
@given(i=st.integers(0, len(GOOD) - 2))
def test_KG_12_removing_any_receipt_but_the_last_is_detected(i: int) -> None:
    chain = GOOD[:i] + GOOD[i + 1 :]
    assert verify_chain(chain) == {"ok": False, "reason": "LINK_BROKEN", "index": i}


@settings(max_examples=50, deadline=None)
@given(perm=st.permutations(range(len(GOOD))))
def test_KG_12_any_reorder_is_detected(perm: list[int]) -> None:
    chain = [GOOD[j] for j in perm]
    v = verify_chain(chain)
    if list(perm) == list(range(len(GOOD))):
        assert v["ok"] is True
    else:
        first_moved = next(k for k, j in enumerate(perm) if j != k)
        assert v == {"ok": False, "reason": "LINK_BROKEN", "index": first_moved}


@pytest.mark.parametrize("keep", range(1, len(GOOD)))
def test_KG_12_dropped_tail_is_a_stated_limitation_not_a_pass(keep: int) -> None:
    # ADR-018 A3/A4: without a checkpoint a truncated chain is indistinguishable from a short one.
    assert verify_chain(GOOD[:keep]) == {
        "ok": True,
        "verified": "chain_only",
        "limitation": "undetectable_without_checkpoint",
    }


def test_KG_12_float_inside_a_receipt_is_malformed_not_hashed() -> None:
    chain = copy.deepcopy(GOOD)
    chain[1]["receipt_version"] = 1.0
    assert verify_chain(chain) == {"ok": False, "reason": "MALFORMED", "index": 1}


# ---- CLI ----------------------------------------------------------------------------------------------------
def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "sl_audit", *args], capture_output=True, text=True, timeout=60)


def test_KG_12_cli_ok_chain_states_the_claim_limit(tmp_path: Path) -> None:
    f = tmp_path / "receipts.json"
    f.write_text(json.dumps(GOOD))
    r = run_cli(str(f))
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["ok"] is True and out["limitation"] == LIMITATION
    assert out["claim"] == CLAIM + DENIALS_NOT_CHECKED_CLAIM  # no --decisions: ADR-018 A denials are not checked
    assert out["receipts"] == len(GOOD)
    assert out["verified"] == "chain_only"  # never plain "verified": the claim names what wasn't checked


def test_KG_12_cli_reports_tampering_with_exit_1(tmp_path: Path) -> None:
    f = tmp_path / "receipts.json"
    f.write_text(json.dumps(GOOD[:1] + GOOD[2:]))
    r = run_cli(str(f))
    assert r.returncode == 1
    assert json.loads(r.stdout)["reason"] == "LINK_BROKEN"


def test_KG_12_cli_accepts_jsonl(tmp_path: Path) -> None:
    f = tmp_path / "receipts.jsonl"
    f.write_text("".join(json.dumps(r) + "\n" for r in GOOD))
    assert run_cli(str(f)).returncode == 0


@pytest.mark.parametrize("text", ['[{"a":1,"a":2}]', "[1.5]", "not json", "{}"])
def test_KG_12_cli_unparseable_or_wrong_shape_is_malformed(tmp_path: Path, text: str) -> None:
    f = tmp_path / "receipts.json"
    f.write_text(text)
    r = run_cli(str(f))
    assert r.returncode == 1
    assert json.loads(r.stdout)["reason"] == "MALFORMED"


def test_KG_12_cli_missing_file_is_a_usage_error(tmp_path: Path) -> None:
    assert run_cli(str(tmp_path / "nope.json")).returncode == 2


# ---- review #91 must-fix 1: structural check before hashing (don't trust the producer) --------------------
from sl_audit.chain import ENUMS, PENDING_CONTRACT, REQUIRED  # noqa: E402

SCHEMA = json.loads((ROOT / "packages/contracts/receipts/decision_receipt.schema.json").read_text())


def test_KG_12_required_and_enums_are_the_contract_ones_modulo_the_declared_pending_delta() -> None:
    # The verifier follows the receipt contract OM-08 (#96) ships: off/monitor receipts carry no
    # policy_bundle_hash and evidence_validation may be NOT_CHECKED. Until that contract is on main the difference
    # is declared in PENDING_CONTRACT; once it lands this test fails and PENDING_CONTRACT must be emptied.
    assert set(SCHEMA["required"]) - set(REQUIRED) == PENDING_CONTRACT["dropped_required"]
    assert set(REQUIRED) <= set(SCHEMA["required"])
    for field, values in ENUMS.items():
        assert set(values) - set(SCHEMA["properties"][field]["enum"]) == PENDING_CONTRACT["added_enum"].get(
            field, set()
        )
        assert set(SCHEMA["properties"][field]["enum"]) <= set(values)


def _resign(chain: list[dict]) -> list[dict]:
    prev = "GENESIS"
    for r in chain:
        r["previous_receipt_hash"] = prev
        r["receipt_hash"] = receipt_hash(r)
        prev = r["receipt_hash"]
    return chain


def test_KG_12_self_consistent_junk_is_malformed() -> None:
    junk = _resign([{"previous_receipt_hash": "GENESIS", "receipt_hash": ""}])
    assert verify_chain(junk) == {"ok": False, "reason": "MALFORMED", "index": 0}


@pytest.mark.parametrize("field", sorted(set(REQUIRED) - {"previous_receipt_hash", "receipt_hash"}))
def test_KG_12_missing_required_field_is_malformed_even_if_rehashed(field: str) -> None:
    chain = copy.deepcopy(GOOD)
    del chain[2][field]
    assert verify_chain(_resign(chain)) == {"ok": False, "reason": "MALFORMED", "index": 2}


@pytest.mark.parametrize(("field", "value"), [("decision", "APPROVE"), ("evidence_validation", "OK")])
def test_KG_12_value_outside_an_enum_is_malformed(field: str, value: str) -> None:
    chain = copy.deepcopy(GOOD)
    chain[1][field] = value
    assert verify_chain(_resign(chain)) == {"ok": False, "reason": "MALFORMED", "index": 1}


@pytest.mark.parametrize("field", ["action_digest", "receipt_hash", "policy_bundle_hash"])
def test_KG_12_hash_field_not_a_sha256_ref_is_malformed(field: str) -> None:
    chain = copy.deepcopy(GOOD)
    chain[3][field] = "sha256:XYZ"
    assert verify_chain(chain)["reason"] == "MALFORMED" and verify_chain(chain)["index"] == 3


def test_KG_12_off_monitor_receipt_without_policy_bundle_hash_and_not_checked_verifies() -> None:
    # what OM-08 (#96) writes in off/monitor: no policy decision ran, I3 didn't run
    chain = copy.deepcopy(GOOD)
    for r in chain:
        r.pop("policy_bundle_hash", None)
        r["evidence_validation"] = "NOT_CHECKED"
    assert verify_chain(_resign(chain)) == {"ok": True, "verified": "chain_only", "limitation": LIMITATION}


# ---- review #91 must-fix 2 (round 2): signatures present but not checked are not a pass -------------------
def _signed(i: int = 0) -> list[dict]:
    chain = copy.deepcopy(GOOD)
    chain[i]["signature"] = "not-a-signature"
    chain[i]["signature_key_id"] = "kid-unknown"
    return chain  # signature fields are outside the hash, so the chain itself still links


@pytest.mark.parametrize("i", range(len(GOOD)))
def test_KG_12_signed_chain_is_unverified_signatures_not_ok(i: int) -> None:
    assert verify_chain(_signed(i)) == {"ok": False, "reason": "UNVERIFIED_SIGNATURES", "index": i}


@pytest.mark.parametrize("field", ["signature", "signature_key_id"])
def test_KG_12_either_signature_field_alone_is_unverified(field: str) -> None:
    chain = copy.deepcopy(GOOD)
    chain[2][field] = "x"
    assert verify_chain(chain) == {"ok": False, "reason": "UNVERIFIED_SIGNATURES", "index": 2}


def test_KG_12_chain_only_accepts_a_signed_chain_and_says_signatures_were_not_checked() -> None:
    assert verify_chain(_signed(1), chain_only=True) == {
        "ok": True,
        "verified": "chain_only",
        "limitation": LIMITATION,
        "signatures": "not_checked",
    }


def test_KG_12_tampering_outranks_unverified_signatures() -> None:
    chain = _signed(0)
    chain[3]["decision"] = "DENY" if chain[3]["decision"] != "DENY" else "ALLOW"
    assert verify_chain(chain) == {"ok": False, "reason": "HASH_MISMATCH", "index": 3}


@pytest.mark.parametrize("value", [5, None, [], "x" * 513])
def test_KG_12_signature_of_the_wrong_type_is_malformed(value: object) -> None:
    chain = copy.deepcopy(GOOD)
    chain[1]["signature"] = value
    assert verify_chain(chain) == {"ok": False, "reason": "MALFORMED", "index": 1}


def test_KG_12_cli_signed_chain_exits_1_unless_chain_only(tmp_path: Path) -> None:
    f = tmp_path / "receipts.json"
    chain = copy.deepcopy(GOOD)
    for r in chain:  # sign-each is ledger-wide: every receipt carries a signature (a partly signed chain is MALFORMED)
        r["signature"], r["signature_key_id"] = "not-a-signature", "kid-unknown"
    f.write_text(json.dumps(chain))
    r = run_cli(str(f))
    out = json.loads(r.stdout)
    assert r.returncode == 1 and out["ok"] is False and out["reason"] == "UNVERIFIED_SIGNATURES"
    assert "signatures were not checked" in out["claim"].lower()
    r = run_cli("--chain-only", str(f))
    out = json.loads(r.stdout)
    assert r.returncode == 0 and out["verified"] == "chain_only" and out["signatures"] == "not_checked"
    assert "signatures were not checked" in out["claim"].lower()


def test_KG_12_cli_help_documents_chain_only() -> None:
    assert "--chain-only" in run_cli("--help").stdout


# ---- review #91 should-fix ------------------------------------------------------------------------------
def test_KG_12_cli_jsonl_parse_error_reports_the_real_index(tmp_path: Path) -> None:
    f = tmp_path / "receipts.jsonl"
    lines = [json.dumps(r) for r in GOOD[:2]] + ['{"a":1.5}'] + [json.dumps(r) for r in GOOD[2:]]
    f.write_text("\n".join(lines) + "\n")
    out = json.loads(run_cli(str(f)).stdout)
    assert out["reason"] == "MALFORMED" and out["index"] == 2 and out["line"] == 3


def test_KG_12_cli_ok_prints_head_hash_and_count(tmp_path: Path) -> None:
    f = tmp_path / "receipts.json"
    f.write_text(json.dumps(GOOD))
    out = json.loads(run_cli(str(f)).stdout)
    assert out["head_receipt_hash"] == GOOD[-1]["receipt_hash"] and out["receipts"] == len(GOOD)


def test_KG_12_cli_help_documents_jsonl_by_suffix() -> None:
    assert ".jsonl" in run_cli("--help").stdout


def test_KG_12_editing_previous_receipt_hash_directly_is_a_hash_mismatch() -> None:
    chain = copy.deepcopy(GOOD)
    chain[2]["previous_receipt_hash"] = GOOD[0]["receipt_hash"]  # it's inside the hash
    assert verify_chain(chain) == {"ok": False, "reason": "HASH_MISMATCH", "index": 2}


@pytest.mark.parametrize("value", [{"receipts": GOOD}, "GENESIS", 7, None])
def test_KG_12_top_level_non_list_is_malformed(value: object) -> None:
    assert verify_chain(value) == {"ok": False, "reason": "MALFORMED", "index": 0}


def test_KG_12_bom_is_rejected_by_the_parser() -> None:
    with pytest.raises(jcs.JcsError):
        jcs.parse("﻿" + json.dumps(GOOD))


@pytest.mark.parametrize("value", [2**53, -(2**53)])
def test_KG_12_int_just_outside_the_safe_range_inside_a_receipt_is_malformed(value: int) -> None:
    chain = copy.deepcopy(GOOD)
    chain[1]["unexpected_counter"] = value
    assert verify_chain(chain) == {"ok": False, "reason": "MALFORMED", "index": 1}


# ---- review #91 must-fix 1 (round 2): the whole DecisionReceipt schema, pinned ------------------------------
COMMON = json.loads((ROOT / "packages/contracts/common.schema.json").read_text())["$defs"]
_REF_KIND = {"uuid": "uuid", "sha256_ref": "sha256", "utc_timestamp": "timestamp"}


def _kind(prop: dict) -> tuple:
    """The schema property as the verifier's FIELDS spec; also pins each $def's pattern to chain.PATTERNS."""
    if "$ref" in prop:
        name = prop["$ref"].rsplit("/", 1)[-1]
        kind = _REF_KIND[name]
        assert COMMON[name] == {"type": "string", "pattern": chain_mod.PATTERNS[kind]}
        return (kind,)
    if "const" in prop:
        return ("const", prop["const"])
    if "enum" in prop:
        return ("enum", tuple(prop["enum"]))
    if "anyOf" in prop:
        assert [_kind(p) for p in prop["anyOf"]] == [("sha256",), ("const", "GENESIS")]
        return ("sha256_or_genesis",)
    assert set(prop) - {"description"} == {"type", "maxLength"} and prop["type"] == "string"
    return ("string", prop["maxLength"])


def test_KG_12_fields_are_the_contract_ones() -> None:
    # Fails on any schema change the verifier hasn't followed; the OM-08 (#96) delta is declared in PENDING_CONTRACT
    # and must be emptied once #96 lands.
    assert SCHEMA["additionalProperties"] is False
    assert set(chain_mod.FIELDS) == set(SCHEMA["properties"])
    for field, prop in SCHEMA["properties"].items():
        mine, theirs = chain_mod.FIELDS[field], _kind({k: v for k, v in prop.items() if k != "description"})
        if mine[0] == "enum":
            added = set(mine[1]) - set(theirs[1])
            assert added == PENDING_CONTRACT["added_enum"].get(field, set()) and set(theirs[1]) <= set(mine[1])
        else:
            assert mine == theirs, field


def _om_repro() -> list[dict]:
    # Om's round-2 repro, applied one field at a time and all at once, each re-hashed so only structure can catch it
    return [
        {"receipt_id": None},
        {"action_id": 7},
        {"policy_decision_id": []},
        {"issued_at": "yesterday"},
        {"receipt_version": "9"},
        {"error_code": "WHATEVER"},
        {"evil_extra": "x"},
        {"approval_id": "not-a-uuid"},
        {"ledger_transaction_id": "00000000-0000-0000-0000-00000000000G"},
        {"receipt_id": "00000000-0000-0000-0000-000000000001\n"},
        {"issued_at": "2026-02-30T00:00:00Z"},
        {"issued_at": "2026-12-01T25:00:00Z"},
        {"issued_at": "2026-12-01T00:00:00+00:00"},
        {"signature_key_id": "k" * 65},
    ]


@pytest.mark.parametrize("patch", _om_repro(), ids=lambda p: next(iter(p)))
def test_KG_12_value_outside_the_contract_is_malformed_even_if_rehashed(patch: dict) -> None:
    chain = copy.deepcopy(GOOD)
    chain[2].update(patch)
    assert verify_chain(_resign(chain)) == {"ok": False, "reason": "MALFORMED", "index": 2}


def test_KG_12_om_repro_all_at_once_is_malformed() -> None:
    chain = copy.deepcopy(GOOD)
    for patch in _om_repro()[:7]:
        chain[0].update(patch)
    assert verify_chain(_resign(chain)) == {"ok": False, "reason": "MALFORMED", "index": 0}


def test_KG_12_optional_fields_absent_still_verify() -> None:
    chain = copy.deepcopy(GOOD)
    for r in chain:
        for f in ("error_code", "approval_id", "ledger_transaction_id"):
            r.pop(f, None)
    assert verify_chain(_resign(chain))["ok"] is True
