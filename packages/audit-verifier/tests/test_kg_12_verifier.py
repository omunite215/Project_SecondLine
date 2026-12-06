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
FIELDS = sorted({k for r in GOOD for k in r if k not in EXCLUDE and k != "previous_receipt_hash"})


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
