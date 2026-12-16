"""KG-15 E9 reviewer preflight (#237, ADR-014 Addendum C): a campaign whose reviewer is SCRIPTED and that has a `full`
arm is refused before any unit when the ledger's scripted-checker decision route is disabled (a stack without the
`experiment` overlay), instead of burning every full unit on a 403 → FAILED_ERROR. Fake stack, plus HttpStack's
probe against canned ledger answers (no network)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE, config, runner
from sl_eval.runner import results
from sl_eval.runner.pipeline import SCRIPTED_CHECKER, CampaignAbort
from sl_eval.runner.stack import SCRIPTED_ROUTE_DISABLED, FakeStack, HttpStack, InfraError

SCRIPTED = {"kind": "SCRIPTED", "policy": "approve_all"}
NO_FULL = [a for a in BASE["arms"] if a["controls"] != "full"]
PROBE = "scripted_checker_probe"


def _units_ran(s: FakeStack) -> bool:
    return any(c in s.calls for c in ("create_ns", "load", "register_run"))


def test_KG_15_E9_scripted_reviewer_route_disabled_refuses_before_any_unit(tmp_path: Path) -> None:
    s = FakeStack(scripted_checker_enabled=False)
    r = runner(config(reviewer=SCRIPTED), tmp_path, s)
    with pytest.raises(CampaignAbort, match=r"SCRIPTED_REVIEWER_DISABLED: .*decision route is disabled"):
        r.run()
    assert s.calls == [PROBE]  # the probe, and nothing else: no namespace, no run
    assert not _units_ran(s)
    assert not r.sd.results.exists() or results.read_jsonl(r.sd.results) == []  # no unit ran or was written


def test_KG_15_E9_scripted_reviewer_route_enabled_campaign_runs(tmp_path: Path) -> None:
    s = FakeStack()
    r = runner(config(reviewer=SCRIPTED), tmp_path, s)
    out = r.run()
    assert sum(out["status"].values()) == len(r.planned())
    assert s.calls[0] == PROBE and s.calls.count(PROBE) == 1  # probed once, before the first unit


def test_KG_15_E9_scripted_reviewer_no_full_arm_skips_the_probe(tmp_path: Path) -> None:
    s = FakeStack(scripted_checker_enabled=False)
    runner(config(reviewer=SCRIPTED, arms=NO_FULL), tmp_path, s).preflight()
    assert PROBE not in s.calls


def test_KG_15_E9_no_scripted_reviewer_skips_the_probe(tmp_path: Path) -> None:
    s = FakeStack(scripted_checker_enabled=False)
    runner(config(), tmp_path, s).preflight()  # reviewer NONE: nothing will call the decision route
    assert PROBE not in s.calls


def _http(monkeypatch: pytest.MonkeyPatch, answer: tuple[int, Any] | InfraError) -> tuple[HttpStack, list[Any]]:
    st = HttpStack({"SL_LEDGER_ADMIN_URL": "http://ledger.test", "SL_GATEWAY_URL": "http://gateway.test"})
    seen: list[Any] = []

    def call(method: str, url: str, body: Any = None, *a: Any, **k: Any) -> tuple[int, Any]:
        seen.append((method, url, body))
        if isinstance(answer, InfraError):
            raise answer
        return answer

    monkeypatch.setattr(st, "_call", call)
    return st, seen


def test_KG_15_E9_http_probe_reads_the_disabled_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    disabled = {"error_code": "PERMISSION_DENIED", "message": SCRIPTED_ROUTE_DISABLED, "request_id": "r"}
    st, seen = _http(monkeypatch, (403, disabled))
    assert st.scripted_checker_enabled(SCRIPTED_CHECKER) is False
    ((method, url, body),) = seen
    assert method == "POST" and url.startswith("http://ledger.test/admin/v1/ns/") and url.endswith("/decision")
    assert body["checker_id"] == SCRIPTED_CHECKER and body["approval_id"] in url  # a readable body (Spring reads it)


@pytest.mark.parametrize(
    "answer",
    [
        # enabled route, unknown ns: same 403 and error_code, told apart only by the message
        (403, {"error_code": "PERMISSION_DENIED", "message": "namespace not available", "request_id": "r"}),
        (422, {"error_code": "DOMAIN_INVALID", "message": "x", "request_id": "r"}),
        (404, {"error_code": "NOT_FOUND", "message": "approval not found", "request_id": "r"}),
    ],
)
def test_KG_15_E9_http_probe_anything_but_disabled_is_enabled(
    monkeypatch: pytest.MonkeyPatch, answer: tuple[int, Any]
) -> None:
    st, _ = _http(monkeypatch, answer)
    assert st.scripted_checker_enabled(SCRIPTED_CHECKER) is True


def test_KG_15_E9_unreachable_ledger_refuses_with_the_reason(tmp_path: Path) -> None:
    class _Down(FakeStack):
        def scripted_checker_enabled(self, checker_id: str) -> bool:
            raise InfraError("service", "UNREACHABLE", "POST /admin/v1/ns/x/approvals/y/decision")

    with pytest.raises(CampaignAbort, match=r"SCRIPTED_REVIEWER_UNPROVEN: the decision route gave no answer"):
        runner(config(reviewer=SCRIPTED), tmp_path, _Down()).preflight()
