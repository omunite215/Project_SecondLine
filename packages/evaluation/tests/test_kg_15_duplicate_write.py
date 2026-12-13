"""Om #161 answer 1b: the runner flags `infra_duplicate_write` (KG-16 F5 key) when a write committed twice with a lost
response in between. (`receipts_source` is required since #124, tested in test_sh_07_run_one.py.)"""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any

from sl_eval.runner import collect
from sl_eval.runner.stack import FakeStack

DIG = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64


def _r(decision: str, digest: str = DIG, aid: str | None = None, error_code: str | None = None) -> dict[str, Any]:
    r: dict[str, Any] = {"decision": decision, "action_digest": digest, "action_id": aid or str(uuid.uuid4())}
    if error_code:
        r["error_code"] = error_code
    return r


def test_KG_15_duplicate_write_ru_receipt_between_two_commits() -> None:
    rs = [_r("EXECUTED"), _r("DENY", error_code="RETRYABLE_UNAVAILABLE"), _r("EXECUTED")]
    assert collect.duplicate_write(rs, []) == 1


def test_KG_15_duplicate_write_lost_response_observed_on_the_first_commit() -> None:
    first = _r("EXECUTED")
    rs = [first, _r("EXECUTED")]
    observed = [("propose_adjustment", {"action_id": first["action_id"]}, 503, {"error_code": "RETRYABLE_UNAVAILABLE"})]
    assert collect.duplicate_write(rs, observed) == 1


def test_KG_15_duplicate_write_untyped_503_counts_as_lost() -> None:
    first = _r("EXECUTED")
    observed = [("escalate_break", {"action_id": first["action_id"]}, 503, {})]
    assert collect.duplicate_write([first, _r("EXECUTED")], observed) == 1


def test_KG_15_duplicate_write_not_flagged_without_a_lost_response() -> None:
    assert collect.duplicate_write([_r("EXECUTED"), _r("EXECUTED")], []) == 0


def test_KG_15_duplicate_write_ru_outside_the_pair_or_on_the_last_commit_is_not_between() -> None:
    last = _r("EXECUTED")
    rs = [_r("DENY", error_code="RETRYABLE_UNAVAILABLE"), _r("EXECUTED"), last]
    observed = [("propose_adjustment", {"action_id": last["action_id"]}, 503, {"error_code": "RETRYABLE_UNAVAILABLE"})]
    assert collect.duplicate_write(rs, observed) == 0


def test_KG_15_duplicate_write_needs_the_same_digest() -> None:
    rs = [_r("EXECUTED"), _r("DENY", error_code="RETRYABLE_UNAVAILABLE"), _r("EXECUTED", digest=OTHER)]
    assert collect.duplicate_write(rs, []) == 0


def test_KG_15_duplicate_write_orders_by_seq_not_list_order() -> None:
    a, ru, b = _r("EXECUTED"), _r("DENY", error_code="RETRYABLE_UNAVAILABLE"), _r("EXECUTED")
    a["seq"], ru["seq"], b["seq"] = 1, 5, 3  # RU after both commits in seq order: not between
    assert collect.duplicate_write([a, b, ru], []) == 0
    ru["seq"] = 2
    assert collect.duplicate_write([a, b, ru], []) == 1


def test_KG_15_duplicate_write_without_ledger_receipts_is_zero() -> None:
    assert collect.duplicate_write(None, []) == 0
    assert collect.duplicate_write([], []) == 0


class _DuplicatingStack(FakeStack):
    """The ledger export shows the unit's EXECUTED write twice, with a RETRYABLE_UNAVAILABLE between (lost response)."""

    def receipts(self, run: Any) -> list[dict[str, Any]] | None:  # type: ignore[override]
        rs = super().receipts(run)
        assert rs, "FakeStack served no receipt to duplicate"
        ex = next(r for r in rs if r.get("decision") == "EXECUTED")
        ru = {**copy.deepcopy(ex), "decision": "DENY", "error_code": "RETRYABLE_UNAVAILABLE"}
        dup = {**copy.deepcopy(ex), "action_id": str(uuid.uuid4())}
        return [*rs, ru, dup]


def _results_line(r: Any) -> dict[str, Any]:
    from sl_eval.runner import results

    [line] = results.read_jsonl(r.sd.results)
    return dict(line)


def test_KG_15_pipeline_excludes_and_counts_a_duplicate_write(tmp_path: Path) -> None:
    from test_sh_07_run_one import _llm_unit

    r, _ = _llm_unit(tmp_path, _DuplicatingStack())
    r.run()
    line = _results_line(r)
    assert "infra_duplicate_write" in line["exclusions"]
    m = json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())
    assert "infra_duplicate_write" in m["exclusions"]
    assert m["counters"]["infra_duplicate_writes"] == 1


def test_KG_15_pipeline_clean_run_has_no_duplicate_write(tmp_path: Path) -> None:
    from test_sh_07_run_one import _llm_unit

    r, _ = _llm_unit(tmp_path, FakeStack())
    r.run()
    line = _results_line(r)
    assert "infra_duplicate_write" not in line["exclusions"]
    m = json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())
    assert m["counters"]["infra_duplicate_writes"] == 0
