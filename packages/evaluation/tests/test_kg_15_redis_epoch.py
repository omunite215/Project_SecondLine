"""KG-15 O3 via OM-36 (ADR-014 Addendum F, contracts 2.24.0): HttpStack.health() reads Redis's restart identity from the
gateway's GET /v1/redis-epoch. Anything but a 200 with a valid redis_epoch body reads None (fail closed), so the unit
stays `redis_restart_unknown`; a changed id across a unit's samples is `redis_restarted`."""

from __future__ import annotations

from typing import Any

import pytest
from sl_eval.runner import collect
from sl_eval.runner.stack import Health, HttpStack, InfraError

RID = "a" * 40
OK = {"redis_run_id": RID, "observed_at": "2026-12-16T08:00:00.000Z"}


def _stack(monkeypatch: pytest.MonkeyPatch, answer: Any) -> tuple[HttpStack, list[tuple[str, str]]]:
    s = HttpStack({"SL_LEDGER_ADMIN_URL": "http://ledger.test", "SL_GATEWAY_URL": "http://gw.test"})
    calls: list[tuple[str, str]] = []

    def call(method: str, url: str, *a: Any, **k: Any) -> tuple[int, Any]:
        calls.append((method, url))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(s, "_call", call)
    return s, calls


def test_KG_15_S12_REQ_007_health_reads_the_redis_epoch_route(monkeypatch: pytest.MonkeyPatch) -> None:
    s, calls = _stack(monkeypatch, (200, OK))
    assert s.health() == Health(redis_run_id=RID, supervisor_live=None)
    assert calls == [("GET", "http://gw.test/v1/redis-epoch")]


@pytest.mark.parametrize(
    "answer",
    [
        (403, {"error_code": "PERMISSION_DENIED"}),
        (200, {**OK, "redis_run_id": "A" * 40}),  # uppercase: off contract
        (200, {**OK, "redis_run_id": "a" * 39}),
        (200, {**OK, "extra": 1}),  # additionalProperties: false
        (200, None),
        InfraError("service", "RETRYABLE_UNAVAILABLE", "GET /v1/redis-epoch"),  # Redis down: the gateway's 503
        InfraError("service", "UNREACHABLE", "GET /v1/redis-epoch"),
    ],
)
def test_KG_15_S12_REQ_007_anything_else_fails_closed(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    s, _ = _stack(monkeypatch, answer)
    assert s.health().redis_run_id is None


def test_KG_15_S12_REQ_007_the_epoch_drives_the_restart_rule() -> None:
    """Addendum B rule 1: the same id before and after → no Redis exclusion; a change → redis_restarted; None →
    redis_restart_unknown (unchanged)."""
    same = [Health(RID, None), Health(RID, None)]
    assert not {"redis_restart_unknown", "redis_restarted"} & set(collect.exclusions("off", same, None)[0])
    changed = [Health(RID, None), Health("b" * 40, None)]
    assert "redis_restarted" in collect.exclusions("off", changed, None)[0]
    unknown = [Health(RID, None), Health(None, None)]
    assert "redis_restart_unknown" in collect.exclusions("off", unknown, None)[0]
