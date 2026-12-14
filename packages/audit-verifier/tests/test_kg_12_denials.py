"""KG-12 missing-denial cross-check (ADR-018 Addendum A) against an OM-32 decision-log export.

The chain is the SH-08 contract vector (test-vectors/receipts/chain.json). The decision log is built to match it:
every DENY receipt has a logged DENY with the same action_id and digest, plus the entries that never get a receipt
(a PERMISSION_DENIED denial, a token-stage DENY with no action_digest)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from sl_audit.__main__ import main
from sl_audit.signed import KeyList
from sl_audit.verify import (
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


def _entry(seq: int, r: dict[str, Any]) -> dict[str, Any]:
    code = r.get("error_code")
    return {
        "seq": seq,
        "run_id": RUN,
        "action_id": r["action_id"],
        "decision": LOG_DECISION.get(r["decision"], r["decision"]),
        "error_code": code,
        "action_digest": r["action_digest"],
        "stage": STAGE.get(code, "policy"),
    }


def _log() -> list[dict[str, Any]]:
    """The receipts' decisions, then two DENYs that never get a receipt (ADR-018)."""
    out = [_entry(i, r) for i, r in enumerate(GOOD, 1)]
    n = len(out)
    out.append({**out[0], "seq": n + 1, "action_id": "5e0002ff-0000-4000-8000-0000000002ff", "decision": "DENY",
                "error_code": "PERMISSION_DENIED", "stage": "policy"})  # fmt: skip
    out.append({**out[0], "seq": n + 2, "action_id": None, "action_digest": None, "decision": "DENY",
                "error_code": "INVALID_TOKEN", "stage": "token"})  # fmt: skip
    return out


def _deny_seq(log: list[dict[str, Any]], code: str) -> int:
    return next(i for i, d in enumerate(log) if d["error_code"] == code and d["decision"] == "DENY")


def _verify(decisions: Any, receipts: Any = None) -> dict[str, Any]:
    return verify_with_denials(
        GOOD if receipts is None else receipts,
        decisions=decisions,
        keys=KEYS,
        checkpoints={"run_id": RUN, "items": [CP]},
        run_id=RUN,
    )


def test_KG_12_denials_cross_checked() -> None:
    v = _verify(_log())
    assert v["ok"] is True
    assert v["denials"] == "cross_checked"
    assert v["verified"] == "checkpointed"
    assert LEDGER_REFUSAL_UNRECEIPTED not in v["limitations"]
    assert "ledger_refusals_unreceipted" not in v


def test_KG_12_denials_not_checked_without_export() -> None:
    base = verify(GOOD, keys=KEYS, checkpoints={"run_id": RUN, "items": [CP]}, run_id=RUN)
    assert _verify(None) == {**base, "denials": "not_checked"}


def test_KG_12_missing_deny_receipt() -> None:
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


def test_KG_12_deny_logged_for_an_action_whose_receipt_is_not_deny() -> None:
    log = _log()
    log[0] = {**log[0], "decision": "DENY", "error_code": "POLICY_DENIED"}  # the receipt for it says ALLOW
    v = _verify(log)
    assert (v["reason"], v["detail"], v["seq"]) == ("TRUNCATED", MISSING_DENY_RECEIPT, 1)


def test_KG_12_orphan_deny_receipt() -> None:
    log = _log()
    i = _deny_seq(log, "POLICY_DENIED")
    log[i] = {**log[i], "decision": "ALLOW", "error_code": None}
    v = _verify(log)
    assert v == {"ok": False, "reason": "MALFORMED", "detail": ORPHAN_DENY_RECEIPT, "index": i}


def test_KG_12_deny_digest_mismatch() -> None:
    log = _log()
    i = _deny_seq(log, "POLICY_DENIED")
    log[i] = {**log[i], "action_digest": "sha256:" + "0" * 64}
    v = _verify(log)
    assert v == {"ok": False, "reason": "HASH_MISMATCH", "detail": DENY_DIGEST_MISMATCH, "seq": i + 1, "index": i}


@pytest.mark.parametrize("code", ["PERMISSION_DENIED", "RETRYABLE_UNAVAILABLE"])
def test_KG_12_no_receipt_codes_are_not_missing(code: str) -> None:
    log = _log()
    log[-2] = {**log[-2], "error_code": code}
    assert _verify(log)["ok"] is True
    log[-2] = {**log[-2], "error_code": "POLICY_DENIED"}  # the same entry with a receipt-bearing code
    assert _verify(log)["detail"] == MISSING_DENY_RECEIPT


def test_KG_12_deny_without_digest_is_not_missing() -> None:
    log = _log()
    log[-1] = {**log[-1], "action_id": "5e0002fe-0000-4000-8000-0000000002fe"}
    assert _verify(log)["ok"] is True
    log[-1] = {**log[-1], "action_digest": "sha256:" + "1" * 64}  # bound before it was denied: needs a receipt
    assert _verify(log)["detail"] == MISSING_DENY_RECEIPT


def test_KG_12_ledger_refusal_without_receipt_is_a_limitation() -> None:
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
        (lambda log: log[0].update(seq=0), "entry 1 is not seq 1"),
        (lambda log: log[1].update(history_incomplete=True), "history_incomplete"),
        (lambda log: log[1].update(run_id="00000000-0000-4000-8000-000000000000"), "another run"),
        (lambda log: log.clear(), "empty"),
    ],
)
def test_KG_12_bad_export_is_malformed(mutate: Any, detail: str) -> None:
    log = _log()
    mutate(log)
    v = _verify(log)
    assert (v["ok"], v["reason"]) == (False, "MALFORMED")
    assert v["detail"].startswith("DECISION_LOG: ")
    assert detail in v["detail"]


def test_KG_12_failing_chain_wins_over_the_export() -> None:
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


def test_KG_12_cli_decisions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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


def test_KG_12_cli_without_decisions_says_not_checked(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(_cli(tmp_path, None)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["denials"] == "not_checked"
    assert "not detected" in out["claim"]


def test_KG_12_cli_missing_decisions_file(tmp_path: Path) -> None:
    argv = [*_cli(tmp_path, None), "--decisions", str(tmp_path / "nope.jsonl")]
    assert main(argv) == 2
