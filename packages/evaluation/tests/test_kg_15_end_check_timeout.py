"""KG-15 (§12 REQ-008, OM-30): the runner's :end-check call outwaits the ledger's drain timeout. Found by the live
#211 check (2026-12-15, stack without the events profile): the ledger answers :end-check only after its 30 s drain
when events never reach Kafka, and the runner's 30 s client timeout raced it, so a supervisor_gap answer came back as
service/UNREACHABLE (every monitor/full unit retried as infra; the #211 preflight refused with the wrong reason)."""

from __future__ import annotations

import io
import urllib.request

import pytest
from sl_eval.runner import stack as stack_mod
from sl_eval.runner.stack import RunHandle

LEDGER_DRAIN_DEFAULT_S = 30.0  # ledger.supervisor.drain-timeout-ms default (RunEndConfig)


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *a: object) -> None:
        return None


def test_KG_15_S12_REQ_008_http_end_check_outwaits_the_ledger_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, float]] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float) -> _Resp:
        seen.append((req.full_url, timeout))
        return _Resp(b'{"supervisor_gap": true, "supervisor_refusals": 0}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    s = stack_mod.HttpStack({"SL_LEDGER_ADMIN_URL": "http://l", "SL_GATEWAY_URL": "http://g"})
    assert s.end_check(RunHandle("r1", "n1"))["supervisor_gap"] is True
    s.export("n1")
    (ec_url, ec_timeout), (_url, other_timeout) = seen
    assert ec_url.endswith(":end-check") and ec_timeout > LEDGER_DRAIN_DEFAULT_S
    assert other_timeout == s.timeout_s  # every other call keeps the stack's own timeout


def test_KG_15_S12_REQ_008_a_longer_stack_timeout_is_kept_for_end_check(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[float] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float) -> _Resp:
        seen.append(timeout)
        return _Resp(b'{"supervisor_gap": false, "supervisor_refusals": 0}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    s = stack_mod.HttpStack({"SL_LEDGER_ADMIN_URL": "http://l", "SL_GATEWAY_URL": "http://g"}, timeout_s=90.0)
    s.end_check(RunHandle("r1", "n1"))
    assert seen == [90.0]
