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


def test_KG_11_om34_200_maps_lines_with_decimal_strings_and_the_ns_scoped_route() -> None:
    r, t, s = reader([(200, body([CASH_1900, SEC]))])
    lines = r.transaction_lines(RUN, TX, ns=NS)
    assert lines is not None and [(ln.account_code, ln.side) for ln in lines] == [("1900", "D"), ("S900", "C")]
    assert lines[0].amount == Decimal("12.34") and lines[0].currency == "USD"
    assert lines[1].quantity == Decimal("300") and lines[1].amount is None
    url, headers = t.calls[0]
    assert url == "http://ledger:8081" + LINES_ROUTE.format(ns=NS, run_id=RUN, transaction_id=TX)
    assert headers["Authorization"] == "Bearer header.payload.sig" and s.audiences == [LEDGER_AUDIENCE]


def test_KG_11_om34_403_is_none_so_i9_alarms() -> None:
    r, _, _ = reader([(403, b"")])
    assert r.transaction_lines(RUN, TX, ns=NS) is None


def test_KG_11_om34_404_is_none_too() -> None:
    r, _, _ = reader([(404, b"")])
    assert r.transaction_lines(RUN, TX, ns=NS) is None


def test_KG_11_om34_422_raises_and_is_not_retried() -> None:
    r, t, _ = reader([(422, b""), (200, body([]))])
    with pytest.raises(LedgerRequestInvalid):
        r.transaction_lines(RUN, TX, ns=NS)
    assert len(t.calls) == 1


def test_KG_11_om34_503_is_retried_then_succeeds() -> None:
    r, t, _ = reader([(503, b""), (200, body([CASH_1900]))])
    lines = r.transaction_lines(RUN, TX, ns=NS)
    assert lines is not None and len(t.calls) == 2


def test_KG_11_om34_persistent_503_raises_so_the_record_stays_unacked() -> None:
    r, t, _ = reader([(503, b""), OSError("refused"), (503, b"")])
    with pytest.raises(LedgerUnavailable):
        r.transaction_lines(RUN, TX, ns=NS)
    assert len(t.calls) == 3


def test_KG_11_om34_redirect_is_unavailable_not_success() -> None:
    r, _, _ = reader([(302, b""), (302, b""), (302, b"")])
    with pytest.raises(LedgerUnavailable):
        r.transaction_lines(RUN, TX, ns=NS)


def test_KG_11_om34_requires_canonical_ns_and_ids() -> None:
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
def test_KG_11_om34_off_shape_lines_fail_closed(line: dict[str, Any]) -> None:
    with pytest.raises(LedgerUnavailable):
        parse_lines(json.loads(body([line])))


def test_KG_11_om34_reader_is_unavailable_until_a_signer_exists() -> None:
    r = HttpLedgerReader("http://ledger:8081", UnavailableSigner())
    assert r.available is False and "NOT_EVALUATED" in r.reason
    assert HttpLedgerReader("http://ledger:8081", FakeSigner()).available is True


def test_KG_11_service_still_needs_the_i9_label_while_the_signer_is_missing() -> None:
    env = {"SL_LEDGER_SUPERVISOR_URL": "http://ledger:8081"}
    with pytest.raises(SystemExit):
        build_supervisor(env, "http://g:8080", "full")
    sup = build_supervisor({**env, "SL_SUPERVISOR_I9": I9_LABEL}, "http://g:8080", "full")
    assert isinstance(sup.ledger, HttpLedgerReader) and sup.i9_available is False
    assert isinstance(
        build_supervisor({"SL_SUPERVISOR_I9": I9_LABEL}, "http://g:8080", "full").ledger, UnavailableLedger
    )


def test_KG_11_i9_passes_the_record_ns_to_the_reader() -> None:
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
