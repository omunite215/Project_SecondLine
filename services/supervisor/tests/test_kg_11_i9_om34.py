"""KG-11 I9 posted-lines reader for OM-34 (#175, contracts 2.21.0): supervisor realm, audience ledger-supervisor,
signer-gated until a signing library passes the 14-day release rule (2026-12-18)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest
from sl_supervisor.__main__ import I9_LABEL, build_supervisor
from sl_supervisor.halt_http import LEDGER_AUDIENCE, UnavailableSigner
from sl_supervisor.ledger import (
    LINES_ROUTE,
    HttpLedgerReader,
    LedgerRequestInvalid,
    LedgerUnavailable,
    UnavailableLedger,
    parse_lines,
)

NS = "0b6d3c1e-2f4a-4b5c-9d8e-7f6a5b4c3d2e"
RUN = "3f2e1d0c-4b5a-4968-8776-655443322110"
TX = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"


class FakeSigner:
    def __init__(self) -> None:
        self.audiences: list[str] = []

    def token(self, audience: str) -> str:
        self.audiences.append(audience)
        return "header.payload.sig"


def body(lines: list[dict[str, Any]]) -> bytes:
    return json.dumps(
        {
            "ns": NS,
            "run_id": RUN,
            "transaction_id": TX,
            "action_id": TX,
            "committed_at": "2026-03-02T14:05:09Z",
            "lines": lines,
        }
    ).encode()


CASH_1900 = {
    "ledger": "cash",
    "entry_ref": "jnl_1",
    "entry_type": "ADJUSTMENT",
    "reverses_entry_ref": None,
    "line_no": 1,
    "account_code": "1900",
    "side": "D",
    "currency": "USD",
    "amount": "12.34",
}
SEC = {
    "ledger": "securities",
    "entry_ref": "mov_1",
    "entry_type": "REVERSAL",
    "reverses_entry_ref": None,
    "line_no": 1,
    "account_code": "S900",
    "side": "C",
    "isin": "XS0000000012",
    "quantity": "300",
}


class Transport:
    def __init__(self, answers: list[tuple[int, bytes] | Exception]) -> None:
        self.answers, self.calls = list(answers), []  # type: ignore[var-annotated]

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
        self.calls.append((url, headers))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def reader(answers: list[tuple[int, bytes] | Exception], **kw: Any) -> tuple[HttpLedgerReader, Transport, FakeSigner]:
    t, s = Transport(answers), FakeSigner()
    return HttpLedgerReader("http://ledger:8081/", s, fetch=t, sleep=lambda _s: None, **kw), t, s


def test_KG_11_om34_200_maps_lines_with_decimal_strings_and_the_ns_scoped_route_S8_REQ_008() -> None:
    r, t, s = reader([(200, body([CASH_1900, SEC]))])
    lines = r.transaction_lines(RUN, TX, ns=NS)
    assert lines is not None and [(ln.account_code, ln.side) for ln in lines] == [("1900", "D"), ("S900", "C")]
    assert lines[0].amount == Decimal("12.34") and lines[0].currency == "USD"
    assert lines[1].quantity == Decimal("300") and lines[1].amount is None
    url, headers = t.calls[0]
    assert url == "http://ledger:8081" + LINES_ROUTE.format(ns=NS, run_id=RUN, transaction_id=TX)
    assert headers["Authorization"] == "Bearer header.payload.sig" and set(s.audiences) == {LEDGER_AUDIENCE}


def test_KG_11_om34_403_is_none_so_i9_alarms_S8_REQ_008() -> None:
    r, _, _ = reader([(403, b"")])
    assert r.transaction_lines(RUN, TX, ns=NS) is None


def test_KG_11_om34_404_is_none_too_S8_REQ_008() -> None:
    r, _, _ = reader([(404, b"")])
    assert r.transaction_lines(RUN, TX, ns=NS) is None


def test_KG_11_om34_422_raises_and_is_not_retried_S8_REQ_008() -> None:
    r, t, _ = reader([(422, b""), (200, body([]))])
    with pytest.raises(LedgerRequestInvalid):
        r.transaction_lines(RUN, TX, ns=NS)
    assert len(t.calls) == 1


def test_KG_11_om34_503_is_retried_then_succeeds_S8_REQ_008() -> None:
    r, t, _ = reader([(503, b""), (200, body([CASH_1900]))])
    lines = r.transaction_lines(RUN, TX, ns=NS)
    assert lines is not None and len(t.calls) == 2


def test_KG_11_om34_persistent_503_raises_so_the_record_stays_unacked_S8_REQ_008() -> None:
    r, t, _ = reader([(503, b""), OSError("refused"), (503, b"")])
    with pytest.raises(LedgerUnavailable):
        r.transaction_lines(RUN, TX, ns=NS)
    assert len(t.calls) == 3


def test_KG_11_om34_redirect_is_unavailable_not_success_S8_REQ_008() -> None:
    r, _, _ = reader([(302, b""), (302, b""), (302, b"")])
    with pytest.raises(LedgerUnavailable):
        r.transaction_lines(RUN, TX, ns=NS)


def test_KG_11_om34_requires_canonical_ns_and_ids_S8_REQ_008() -> None:
    r, t, _ = reader([(200, body([]))])
    for ns, run, tx in ((None, RUN, TX), ("not-a-uuid", RUN, TX), (NS, RUN.upper(), TX), (NS, RUN, "x/../y")):
        with pytest.raises(LedgerRequestInvalid):
            r.transaction_lines(run, tx, ns=ns)
    assert t.calls == []


@pytest.mark.parametrize(
    "line",
    [
        {**CASH_1900, "amount": 12.34},  # a JSON number is never money
        {**CASH_1900, "side": "DR"},
        {**CASH_1900, "ledger": "other"},
    ],
)
def test_KG_11_om34_off_shape_lines_fail_closed_S8_REQ_008(line: dict[str, Any]) -> None:
    with pytest.raises(LedgerUnavailable):
        parse_lines(json.loads(body([line])), NS, RUN, TX)


def test_KG_11_om34_reader_is_unavailable_until_a_signer_exists_S8_REQ_008() -> None:
    r = HttpLedgerReader("http://ledger:8081", UnavailableSigner())
    assert r.available is False and "NOT_EVALUATED" in r.reason
    assert HttpLedgerReader("http://ledger:8081", FakeSigner()).available is True


def test_KG_11_service_still_needs_the_i9_label_while_the_signer_is_missing_S8_REQ_008() -> None:
    env = {"SL_LEDGER_SUPERVISOR_URL": "http://ledger:8081"}
    with pytest.raises(SystemExit):
        build_supervisor(env, "http://g:8080", "full")
    sup = build_supervisor({**env, "SL_SUPERVISOR_I9": I9_LABEL}, "http://g:8080", "full")
    assert isinstance(sup.ledger, HttpLedgerReader) and sup.i9_available is False
    assert isinstance(
        build_supervisor({"SL_SUPERVISOR_I9": I9_LABEL}, "http://g:8080", "full").ledger, UnavailableLedger
    )


def test_KG_11_i9_passes_the_record_ns_to_the_reader_S8_REQ_008() -> None:
    from sl_supervisor.events import Event
    from sl_supervisor.invariants import i9_suspense
    from sl_supervisor.state import RunState

    seen: list[str | None] = []

    class Spy:
        available = True

        def transaction_lines(self, run_id: str, transaction_id: str, ns: str | None = None) -> list[Any] | None:
            seen.append(ns)
            return []

    e = Event.from_envelope(
        {
            "event_id": "11111111-1111-4111-8111-111111111111",
            "event_type": "ledger.adjustment_posted",
            "run_id": RUN,
            "aggregate_type": "break",
            "aggregate_id": "brk_1",
            "aggregate_version": 1,
            "occurred_at": "2026-03-02T17:00:00Z",
            "committed_at": "2026-03-02T17:00:00Z",
            "actor_id": "agt_1",
            "transaction_id": TX,
        }
    )
    i9_suspense.check(e, RunState(), Spy(), ns=NS)
    assert seen == [NS]


class OnceSigner:
    """Signs once (start-up), then fails: a real signer that breaks after boot (review #192 must-fix 2)."""

    def __init__(self) -> None:
        self.n = 0

    def token(self, audience: str) -> str:
        from sl_supervisor.halt_http import SignerUnavailable

        self.n += 1
        if self.n > 1:
            raise SignerUnavailable("key gone")
        return "header.payload.sig"


def test_KG_11_om34_empty_lines_fail_closed_S8_REQ_008() -> None:
    r, _, _ = reader([(200, body([]))])
    with pytest.raises(LedgerUnavailable):
        r.transaction_lines(RUN, TX, ns=NS)


@pytest.mark.parametrize("key", ["ns", "run_id", "transaction_id"])
def test_KG_11_om34_body_ids_must_match_the_request_S8_REQ_008(key: str) -> None:
    b = json.loads(body([CASH_1900]))
    b[key] = "00000000-0000-4000-8000-000000000000"
    r, _, _ = reader([(200, json.dumps(b).encode())])
    with pytest.raises(LedgerUnavailable):
        r.transaction_lines(RUN, TX, ns=NS)


@pytest.mark.parametrize(
    "line",
    [
        {k: v for k, v in CASH_1900.items() if k != "currency"},  # a cash line needs its currency
        {**CASH_1900, "currency": "usd"},
        {**CASH_1900, "amount": "NaN"},
        {**CASH_1900, "amount": "Infinity"},
        {**CASH_1900, "amount": "1e3"},
        {**SEC, "quantity": "-Infinity"},
    ],
)
def test_KG_11_om34_schema_patterns_for_currency_and_decimals_S8_REQ_008(line: dict[str, Any]) -> None:
    with pytest.raises(LedgerUnavailable):
        parse_lines(json.loads(body([line])), NS, RUN, TX)


def test_KG_11_om34_availability_is_decided_once_and_a_later_signer_failure_stops_the_record_S8_REQ_008() -> None:
    from sl_supervisor.halt_http import SignerUnavailable

    t = Transport([(200, body([CASH_1900]))])
    r = HttpLedgerReader("http://ledger:8081", OnceSigner(), fetch=t, sleep=lambda _s: None)
    assert r.available is True  # decided at start-up, a plain attribute
    with pytest.raises(SignerUnavailable):  # never a silent skip: the record stays unacked, the service stops
        r.transaction_lines(RUN, TX, ns=NS)
    assert r.available is True and t.calls == []


def test_KG_11_om34_http_reader_feeds_i9_a_violation_on_an_agent_1900_line_S8_REQ_008() -> None:
    from sl_supervisor.events import Event
    from sl_supervisor.invariants import i9_suspense
    from sl_supervisor.state import RunState

    r, _, _ = reader([(200, body([CASH_1900]))])
    e = Event.from_envelope(
        {
            "event_id": "22222222-2222-4222-8222-222222222222",
            "event_type": "ledger.adjustment_posted",
            "run_id": RUN,
            "aggregate_type": "break",
            "aggregate_id": "brk_1",
            "aggregate_version": 1,
            "occurred_at": "2026-03-02T17:00:00Z",
            "committed_at": "2026-03-02T17:00:00Z",
            "actor_id": "agt_1",
            "transaction_id": TX,
        }
    )
    [status] = i9_suspense.check(e, RunState(), r, ns=NS)
    assert status.invariant == "I9" and status.violated is True


def test_KG_11_om34_logs_the_refusal_code_never_the_token_S8_REQ_008() -> None:
    logged: list[dict[str, Any]] = []
    t = Transport([(403, json.dumps({"code": "PERMISSION_DENIED", "message": "token rejected"}).encode())])
    r = HttpLedgerReader("http://ledger:8081", FakeSigner(), fetch=t, sleep=lambda _s: None, log=logged.append)
    assert r.transaction_lines(RUN, TX, ns=NS) is None
    assert logged and logged[-1]["code"] == "PERMISSION_DENIED" and logged[-1]["status"] == 403
    assert "header.payload.sig" not in json.dumps(logged)
