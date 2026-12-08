"""KG-12 (§12, REQ-009, T-SEC-05, SEC-09, ADR-012 ADR-018): an independent verifier recomputes receipt hashes and
chain links from the SH-08 contract alone and reports tampering with the closed verdict set. A chain without an
external checkpoint can't show a dropped tail, and the verifier says so instead of claiming "verified"."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sl_audit import jcs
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
    assert v == {"ok": True, "limitation": LIMITATION}


@pytest.mark.parametrize("case", CHAIN["tamper"], ids=[c["name"] for c in CHAIN["tamper"]])
def test_KG_12_tamper_vectors_give_the_expected_verdict(case: dict) -> None:
    assert verify_chain(case["receipts"]) == case["expect"]


# ---- properties beyond the fixed vectors: any edit, removal or reorder is caught --------------------------
# free-form fields only: editing an enum or a sha256_ref field is MALFORMED (structural check, review #91), tested below
FIELDS = sorted(
    {k for r in GOOD for k in r if k not in EXCLUDE}
    - {"previous_receipt_hash", "decision", "evidence_validation", "action_digest", "policy_bundle_hash"}
)


@settings(max_examples=200, deadline=None)
@given(i=st.integers(0, len(GOOD) - 1), field=st.sampled_from(FIELDS), salt=st.text(min_size=1, max_size=8))
def test_KG_12_any_field_edit_without_rehash_is_a_hash_mismatch(i: int, field: str, salt: str) -> None:
    chain = copy.deepcopy(GOOD)
    if field not in chain[i]:
        return
    chain[i][field] = f"{chain[i][field]}{salt}"
    assert verify_chain(chain) == {"ok": False, "reason": "HASH_MISMATCH", "index": i}


@settings(max_examples=200, deadline=None)
@given(i=st.integers(0, len(GOOD) - 2), field=st.sampled_from(FIELDS), salt=st.text(min_size=1, max_size=8))
def test_KG_12_an_edit_rehashed_in_place_breaks_the_next_link(i: int, field: str, salt: str) -> None:
    chain = copy.deepcopy(GOOD)
    if field not in chain[i]:
        return
    chain[i][field] = f"{chain[i][field]}{salt}"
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
    assert verify_chain(GOOD[:keep]) == {"ok": True, "limitation": "undetectable_without_checkpoint"}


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
    assert out["ok"] is True and out["limitation"] == LIMITATION and out["claim"] == CLAIM
    assert out["receipts"] == len(GOOD)
    assert "verified" not in r.stdout.lower().replace("unverified", "")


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
    assert verify_chain(_resign(chain)) == {"ok": True, "limitation": LIMITATION}


# ---- review #91 must-fix 2: signatures present but not checked are said so --------------------------------
def test_KG_12_garbage_signature_is_reported_as_not_checked() -> None:
    chain = copy.deepcopy(GOOD)
    chain[0]["signature"] = "not-a-signature"
    chain[0]["signature_key_id"] = "kid-unknown"
    v = verify_chain(chain)  # signature fields are outside the hash, so the chain itself still links
    assert v == {"ok": True, "limitation": LIMITATION, "signatures": "not_checked"}


def test_KG_12_cli_says_signatures_were_not_checked(tmp_path: Path) -> None:
    chain = copy.deepcopy(GOOD)
    chain[1]["signature"] = "AAAA"
    f = tmp_path / "receipts.json"
    f.write_text(json.dumps(chain))
    out = json.loads(run_cli(str(f)).stdout)
    assert out["signatures"] == "not_checked" and "signatures were not checked" in out["claim"].lower()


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
