"""KG-12 missing-denial cross-check (ADR-018 Addendum A, T-SEC-05) against an OM-32 decision-log export.

The chain is the SH-08 contract vector (test-vectors/receipts/chain.json). The decision log is built to match it, on
the `decision_log_entry` contract shape: every DENY receipt has a logged DENY with the same action_id and digest, plus
the entries that never get a receipt (a PERMISSION_DENIED denial, a token-stage DENY with no action_digest)."""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sl_audit import verify as verify_mod
from sl_audit.__main__ import main
from sl_audit.chain import PATTERNS
from sl_audit.signed import KeyList
from sl_audit.verify import (
    DECISION_LOG_RUN_NOT_BOUND,
    DECISION_LOG_TAIL_UNBOUND,
    DENY_DIGEST_MISMATCH,
    LEDGER_REFUSAL_UNRECEIPTED,
    MISSING_DENY_RECEIPT,
    ORPHAN_DENY_RECEIPT,
    cross_check_denials,
    verify,
    verify_with_denials,
)

ROOT = Path(__file__).resolve().parents[3]
VECTORS = ROOT / "packages/contracts/test-vectors/receipts"
CHAIN = json.loads((VECTORS / "chain.json").read_text())
KEYS_DOC = json.loads((VECTORS / "public_keys.json").read_text())
CP = json.loads((VECTORS / "signatures.json").read_text())["checkpoint"]["checkpoint"]
RUN = CP["chain_scope"]
GOOD = [e["receipt"] for e in CHAIN["receipts"]]
KEYS = KeyList(KEYS_DOC, allow_test_keys=True)
STAGE = {"POLICY_DENIED": "policy", "STATE_CONFLICT": "ledger"}
LOG_DECISION = {"EXECUTED": "ALLOW"}  # the ledger's EXECUTED receipt follows a gateway ALLOW


def _base(seq: int) -> dict[str, Any]:
    """The decision_log_entry required keys (+ seq), as the OM-32 export serves them."""
    return {
        "decision_id": str(uuid.uuid5(uuid.UUID(RUN), f"d{seq}")),
        "run_id": RUN,
        "tool": "propose_adjustment",
        "controls": "full",
        "at": "2026-12-13T00:00:00Z",
        "seq": seq,
    }


def _entry(seq: int, r: dict[str, Any]) -> dict[str, Any]:
    code = r.get("error_code")
    e = {
        **_base(seq),
        "action_id": r["action_id"],
        "decision": LOG_DECISION.get(r["decision"], r["decision"]),
        "action_digest": r["action_digest"],
        "stage": STAGE.get(code, "policy"),
    }
    if code:
        e["error_code"] = code
    return e


def _log() -> list[dict[str, Any]]:
    """The receipts' decisions, then two DENYs that never get a receipt (ADR-018)."""
    out = [_entry(i, r) for i, r in enumerate(GOOD, 1)]
    n = len(out)
    out.append({**out[0], "seq": n + 1, "action_id": "5e0002ff-0000-4000-8000-0000000002ff", "decision": "DENY",
                "error_code": "PERMISSION_DENIED", "stage": "policy"})  # fmt: skip
    out.append({**_base(n + 2), "tool": "get_break", "decision": "DENY", "stage": "token"})  # no action_id/digest
    return out


def _deny_seq(log: list[dict[str, Any]], code: str) -> int:
    return next(i for i, d in enumerate(log) if d.get("error_code") == code and d["decision"] == "DENY")


def _verify(decisions: Any, receipts: Any = None) -> dict[str, Any]:
    return verify_with_denials(
        GOOD if receipts is None else receipts,
        decisions=decisions,
        keys=KEYS,
        checkpoints={"run_id": RUN, "items": [CP]},
        run_id=RUN,
    )


def test_KG_12_ADR_018_A_T_SEC_05_denials_cross_checked() -> None:
    v = _verify(_log())
    assert v["ok"] is True
    assert v["denials"] == "cross_checked"
    assert v["verified"] == "checkpointed"
    assert LEDGER_REFUSAL_UNRECEIPTED not in v["limitations"]
    assert "ledger_refusals_unreceipted" not in v


def test_KG_12_ADR_018_A_T_SEC_05_denials_not_checked_without_export() -> None:
    base = verify(GOOD, keys=KEYS, checkpoints={"run_id": RUN, "items": [CP]}, run_id=RUN)
    assert _verify(None) == {**base, "denials": "not_checked"}


def test_KG_12_ADR_018_A_T_SEC_05_missing_deny_receipt() -> None:
    log = _log()
    i = _deny_seq(log, "POLICY_DENIED")
    dropped = [r for r in GOOD if r["action_id"] != log[i]["action_id"]]
    # the chain without that receipt no longer links, so check the rule on its own
    v = cross_check_denials(dropped, log, run_id=RUN)
    assert v == {
        "ok": False,
        "reason": "TRUNCATED",
        "detail": MISSING_DENY_RECEIPT,
        "seq": i + 1,
        "action_id": log[i]["action_id"],
    }


def test_KG_12_ADR_018_A_T_SEC_05_deny_logged_for_an_action_whose_receipt_is_not_deny() -> None:
    log = _log()
    log[0] = {**log[0], "decision": "DENY", "error_code": "POLICY_DENIED"}  # the receipt for it says ALLOW
    v = _verify(log)
    assert (v["reason"], v["detail"], v["seq"]) == ("TRUNCATED", MISSING_DENY_RECEIPT, 1)


def test_KG_12_ADR_018_A_T_SEC_05_orphan_deny_receipt() -> None:
    log = _log()
    i = _deny_seq(log, "POLICY_DENIED")
    log[i] = {k: v for k, v in {**log[i], "decision": "ALLOW"}.items() if k != "error_code"}
    v = _verify(log)
    assert v == {"ok": False, "reason": "MALFORMED", "detail": ORPHAN_DENY_RECEIPT, "index": i}


def test_KG_12_ADR_018_A_T_SEC_05_deny_digest_mismatch() -> None:
    log = _log()
    i = _deny_seq(log, "POLICY_DENIED")
    log[i] = {**log[i], "action_digest": "sha256:" + "0" * 64}
    v = _verify(log)
    assert v == {"ok": False, "reason": "HASH_MISMATCH", "detail": DENY_DIGEST_MISMATCH, "seq": i + 1, "index": i}


@pytest.mark.parametrize("code", ["PERMISSION_DENIED", "RETRYABLE_UNAVAILABLE"])
def test_KG_12_ADR_018_A_T_SEC_05_no_receipt_codes_are_not_missing(code: str) -> None:
    log = _log()
    log[-2] = {**log[-2], "error_code": code}
    assert _verify(log)["ok"] is True
    log[-2] = {**log[-2], "error_code": "POLICY_DENIED"}  # the same entry with a receipt-bearing code
    assert _verify(log)["detail"] == MISSING_DENY_RECEIPT


def test_KG_12_ADR_018_A_T_SEC_05_deny_without_digest_is_not_missing() -> None:
    log = _log()
    log[-1] = {**log[-1], "action_id": "5e0002fe-0000-4000-8000-0000000002fe"}
    assert _verify(log)["ok"] is True
    log[-1] = {**log[-1], "action_digest": "sha256:" + "1" * 64}  # bound before it was denied: needs a receipt
    assert _verify(log)["detail"] == MISSING_DENY_RECEIPT


def test_KG_12_ADR_018_A_T_SEC_05_ledger_refusal_without_receipt_is_a_limitation() -> None:
    log = _log()
    log[-2] = {**log[-2], "error_code": "STATE_CONFLICT", "stage": "ledger"}
    v = _verify(log)
    assert v["ok"] is True
    assert v["limitations"][-1] == LEDGER_REFUSAL_UNRECEIPTED
    assert v["ledger_refusals_unreceipted"] == 1


@pytest.mark.parametrize(
    ("mutate", "detail"),
    [
        (lambda log: log.pop(2), "entry 3 is not seq 3"),
        (lambda log: log[0].update(seq=0), "entry 1 has an invalid seq"),
        # review #197 M1: every entry is checked against decision_log_entry (+ seq); the per-entry flag is not a key
        (lambda log: log[1].update(history_incomplete=True), "unknown key history_incomplete"),
        (lambda log: log[1].update(action_digset=log[1].pop("action_digest")), "unknown key action_digset"),
        (lambda log: log[1].pop("action_digest") and log[1].update(action_digest="sha256:XYZ"), "action_digest"),
        (lambda log: log[1].update(stage="gateway"), "stage"),
        (lambda log: log[1].update(decision="deny"), "decision"),
        (lambda log: log[1].pop("controls"), "missing controls"),
        (lambda log: log[1].update(seq=True), "seq"),
        (lambda log: log[1].update(break_id="brk_dev00001"), "break_id"),  # opaque ids never reveal a split
        (lambda log: log[1].update(proposed_action={"type": "ADJUSTMENT", "agent_explanation": "x"}), "proposed"),
        (lambda log: log[1].update(run_id="00000000-0000-4000-8000-000000000000"), "another run"),
        (lambda log: log.clear(), "empty"),
    ],
)
def test_KG_12_ADR_018_A_T_SEC_05_bad_export_is_malformed(mutate: Any, detail: str) -> None:
    log = _log()
    mutate(log)
    v = _verify(log)
    assert (v["ok"], v["reason"]) == (False, "MALFORMED")
    assert v["detail"].startswith("DECISION_LOG: ")
    assert detail in v["detail"]


def test_KG_12_ADR_018_A_T_SEC_05_failing_chain_wins_over_the_export() -> None:
    bad = copy.deepcopy(GOOD)
    bad[1]["decision"] = "ALLOW"
    assert _verify(_log(), bad)["reason"] == verify(bad, keys=KEYS)["reason"]


def _cli(tmp_path: Path, log: list[dict[str, Any]] | str | None) -> list[str]:
    r, k, c = tmp_path / "r.json", tmp_path / "keys.json", tmp_path / "r.checkpoints.json"
    r.write_text(json.dumps(GOOD))
    k.write_text(json.dumps(KEYS_DOC))
    c.write_text(json.dumps({"run_id": RUN, "items": [CP]}))
    argv = [str(r), "--keys", str(k), "--checkpoints", str(c), "--run-id", RUN, "--allow-test-key"]
    if log is not None:
        d = tmp_path / "decisions.jsonl"
        d.write_text(log if isinstance(log, str) else "".join(json.dumps(e) + "\n" for e in log))
        argv += ["--decisions", str(d)]
    return argv


def test_KG_12_ADR_018_A_T_SEC_05_cli_decisions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(_cli(tmp_path, _log())) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["denials"] == "cross_checked"
    assert "ADR-018 Addendum A" in out["claim"] and "not detected" not in out["claim"]

    log = _log()
    log[0] = {**log[0], "decision": "DENY", "error_code": "POLICY_DENIED"}
    assert main(_cli(tmp_path, log)) == 1
    assert json.loads(capsys.readouterr().out)["detail"] == MISSING_DENY_RECEIPT

    assert main(_cli(tmp_path, '{"seq": 1,\n')) == 1
    assert json.loads(capsys.readouterr().out)["detail"].startswith("DECISION_LOG: unparseable")


def test_KG_12_ADR_018_A_T_SEC_05_cli_without_decisions_says_not_checked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_cli(tmp_path, None)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["denials"] == "not_checked"
    assert "not detected" in out["claim"]


def test_KG_12_ADR_018_A_T_SEC_05_cli_missing_decisions_file(tmp_path: Path) -> None:
    argv = [*_cli(tmp_path, None), "--decisions", str(tmp_path / "nope.jsonl")]
    assert main(argv) == 2


# ---- review #197 M2: the export is bound to one run --------------------------------------------------------------
def test_KG_12_ADR_018_A_T_SEC_05_mixed_runs_are_malformed_without_run_id() -> None:
    log = _log()
    log[1] = {**log[1], "run_id": "00000000-0000-4000-8000-000000000000"}
    v = cross_check_denials(GOOD, log, run_id=None)
    assert v["reason"] == "MALFORMED" and v["detail"].endswith("entry 2 belongs to another run than entry 1")


def test_KG_12_ADR_018_A_T_SEC_05_without_run_id_the_export_is_not_bound() -> None:
    v = verify_with_denials(GOOD, decisions=_log(), keys=KEYS, checkpoints={"run_id": RUN, "items": [CP]})
    assert v["ok"] is True and DECISION_LOG_RUN_NOT_BOUND in v["limitations"]
    assert DECISION_LOG_RUN_NOT_BOUND not in _verify(_log())["limitations"]


def test_KG_12_ADR_018_A_T_SEC_05_cli_qualifies_an_unbound_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = [a for a in _cli(tmp_path, _log()) if a not in ("--run-id", RUN)]
    assert main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert DECISION_LOG_RUN_NOT_BOUND in out["limitations"] and "not bound to a run" in out["claim"]


# ---- review #197 M3: the claim covers only the supplied export --------------------------------------------------
def test_KG_12_ADR_018_A_T_SEC_05_claim_is_limited_to_the_supplied_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = _log()
    assert main(_cli(tmp_path, log)) == 0
    out = json.loads(capsys.readouterr().out)
    n = len(log)
    assert out["decision_entries"] == n and DECISION_LOG_TAIL_UNBOUND in out["limitations"]
    assert f"in the supplied export ({n} entries, seq 1..{n})" in out["claim"]
    assert "run's decision log" not in out["claim"]


def test_KG_12_ADR_018_A_T_SEC_05_a_cut_tail_still_passes_but_says_so() -> None:
    """A JSONL cut before an unreceipted DENY carries no next_after_seq: the verifier can't see it, so it says so."""
    log = _log()
    i = _deny_seq(log, "POLICY_DENIED")
    v = cross_check_denials(GOOD[:i], log[:i], run_id=RUN)  # the receipt and the DENY both cut at the same point
    assert v["ok"] is True and v["decision_entries"] == i


# ---- review #197 nit: every DENY receipt per action_id is checked, not just the first --------------------------
def test_KG_12_ADR_018_A_T_SEC_05_a_second_deny_receipt_for_one_action_is_checked() -> None:
    log = _log()
    i = _deny_seq(log, "POLICY_DENIED")
    second = {**GOOD[i], "action_digest": "sha256:" + "2" * 64}
    v = cross_check_denials([*GOOD, second], log, run_id=RUN)
    assert (v["ok"], v["detail"], v["index"]) == (False, ORPHAN_DENY_RECEIPT, len(GOOD))


# ---- review #197 M1: DECISION_FIELDS is the contract's decision_log_entry, pinned --------------------------------
CONTRACTS = ROOT / "packages/contracts"
ENTRY = json.loads((CONTRACTS / "runs/decision_log_entry.schema.json").read_text())
COMMON = json.loads((CONTRACTS / "common.schema.json").read_text())["$defs"]


def _resolve(ref: str) -> dict[str, Any]:
    path, _, frag = ref.partition("#")
    doc = json.loads(((CONTRACTS / "runs") / path).resolve().read_text())
    for part in frag.strip("/").split("/"):
        doc = doc[part]
    return doc


def _entry_kind(name: str, prop: dict[str, Any]) -> tuple[Any, ...]:
    prop = {k: v for k, v in prop.items() if k != "description"}
    if name == "proposed_action":
        assert prop == {
            "allOf": [{"$ref": "../actions/proposed_action.schema.json"}, {"not": {"required": ["agent_explanation"]}}]
        }
        return ("proposed_action",)
    if "$ref" in prop:
        target = {k: v for k, v in _resolve(prop["$ref"]).items() if k != "description"}
        if "enum" in target:
            return ("enum", tuple(target["enum"]))
        def_name = prop["$ref"].rsplit("/", 1)[-1]
        if def_name == "opaque_id":
            assert target["pattern"] == verify_mod.OPAQUE_ID and target["not"]["pattern"] == verify_mod.OPAQUE_ID_NOT
            return ("opaque_id",)
        kind = {"uuid": "uuid", "sha256_ref": "sha256", "utc_timestamp": "timestamp"}[def_name]
        assert target == {"type": "string", "pattern": PATTERNS[kind]}
        return (kind,)
    if "enum" in prop:
        return ("enum", tuple(prop["enum"]))
    assert prop == {"type": "integer", "minimum": 1}
    return ("int_min", 1)


def test_KG_12_ADR_018_A_T_SEC_05_decision_fields_are_the_contract_ones() -> None:
    """Fails on any decision_log_entry change the stdlib verifier hasn't followed (review #197 M1)."""
    assert ENTRY["additionalProperties"] is False
    assert set(verify_mod.DECISION_FIELDS) == set(ENTRY["properties"])
    assert set(verify_mod.DECISION_REQUIRED) == {*ENTRY["required"], "seq"}
    for name, prop in ENTRY["properties"].items():
        assert verify_mod.DECISION_FIELDS[name] == _entry_kind(name, prop), name
