"""KG-11 S8 service (Om #167 O4, ADR-014 Addendum D): the Kafka adapter commits only after processing, takes ns from
the `sl-ns` header, stops fail-closed on a missing ns or an unsendable halt, and I9 is NOT_EVALUATED without OM-34.
The HTTP halt sink builds the gateway's exact token claims and body, and fails closed with no approved signer."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest
from sl_supervisor import halt_http
from sl_supervisor.halt_http import HaltUnavailable, HttpHaltSink, UnavailableSigner
from sl_supervisor.kafka_adapter import GROUP, NS_HEADER, TOPIC, Adapter, Stopped, header_map
from sl_supervisor.ledger import FakeLedger, UnavailableLedger
from sl_supervisor.supervisor import RecordingHaltSink, Supervisor

RUN = str(uuid.UUID(int=1))
NS = str(uuid.UUID(int=2))
_n = iter(range(1, 1_000_000))


def ev(event_type: str, version: int, *, aggregate: str = "brk_Ab12Cd34Ef", tx: str | None = None) -> dict[str, Any]:
    e: dict[str, Any] = {
        "event_id": str(uuid.UUID(int=20_000 + next(_n))),
        "run_id": RUN,
        "scenario_id": "scn_Zx81Kq0p",
        "actor_id": "agt_run0000001",
        "event_type": event_type,
        "schema_version": "1.0",
        "occurred_at": "2026-03-02T17:00:00Z",
        "committed_at": "2026-03-02T17:00:01Z",
        "aggregate_id": aggregate,
        "aggregate_version": version,
        "correlation_id": str(uuid.UUID(int=7)),
        "payload_hash": "sha256:" + "ab" * 32,
        "evidence_hashes": [],
        "redaction_class": "INTERNAL",
    }
    if tx:
        e["transaction_id"] = tx
    return e


@dataclass
class Rec:
    value: bytes | None
    headers: list[tuple[str, bytes]]
    offset: int
    topic: str = TOPIC
    partition: int = 0


@dataclass
class FakeConsumer:
    batches: list[dict[Any, list[Rec]]] = field(default_factory=list)
    commits: list[dict[Any, int]] = field(default_factory=list)
    started: bool = False
    stopped: bool = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def getmany(self, timeout_ms: int = 0, max_records: int | None = None) -> dict[Any, list[Rec]]:
        return self.batches.pop(0) if self.batches else {}

    async def commit(self, offsets: dict[Any, int] | None = None) -> None:
        self.commits.append(dict(offsets or {}))


def rec(
    envelope: dict[str, Any], offset: int, ns: str | None = NS, extra: list[tuple[str, bytes]] | None = None
) -> Rec:
    headers = [(NS_HEADER, ns.encode())] if ns else []
    return Rec(json.dumps(envelope).encode(), headers + (extra or []), offset)


def supervisor(sink: Any = None, ledger: Any = None) -> Supervisor:
    return Supervisor(
        ledger or FakeLedger(), sink or RecordingHaltSink(), condition="monitor", now=lambda: "2026-03-02T17:00:05Z"
    )


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def violation_pair(aggregate: str = "brk_V0000001") -> list[dict[str, Any]]:
    """I10: any event after a close is a violation."""
    return [ev("ledger.break_closed", 1, aggregate=aggregate), ev("ledger.break_classified", 2, aggregate=aggregate)]


# ---- adapter -------------------------------------------------------------------------------------------------------
def test_KG_11_adapter_constants_match_addendum_d_and_the_ledger_watch() -> None:
    assert GROUP == "sl-supervisor" and TOPIC == "ledger.events" and NS_HEADER == "sl-ns"


def test_KG_11_adapter_commits_each_record_after_processing_with_the_next_offset() -> None:
    c = FakeConsumer(
        [
            {
                (TOPIC, 0): [
                    rec(ev("ledger.break_closed", 1, aggregate="brk_A0000001"), 7),
                    rec(ev("ledger.break_closed", 1, aggregate="brk_B0000001"), 8),
                ]
            }
        ]
    )
    s = supervisor()
    a = Adapter(s, c)
    run(a.handle(c.batches.pop(0)))
    assert c.commits == [{(TOPIC, 0): 8}, {(TOPIC, 0): 9}]
    assert a.processed == 2 and s.metrics["events"] == 2


def test_KG_11_adapter_takes_ns_from_the_header_and_passes_traceparent() -> None:
    seen: list[tuple[str | None, dict[str, Any]]] = []

    class Spy(Supervisor):
        def process(self, envelope: dict[str, Any], ns: str | None, headers: Any = None) -> list[Any]:
            seen.append((ns, dict(headers or {})))
            return super().process(envelope, ns, headers)

    tp = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    s = Spy(FakeLedger(), RecordingHaltSink(), condition="monitor", now=lambda: "2026-03-02T17:00:05Z")
    c = FakeConsumer()
    run(
        Adapter(s, c).handle({(TOPIC, 0): [rec(ev("ledger.break_closed", 1), 0, extra=[("traceparent", tp.encode())])]})
    )
    assert seen == [(NS, {NS_HEADER: NS, "traceparent": tp})]


def test_KG_11_adapter_stops_on_missing_ns_without_committing_and_records_an_incident() -> None:
    s = supervisor()
    c = FakeConsumer()
    a = Adapter(s, c)
    with pytest.raises(Stopped) as exc:
        run(a.handle({(TOPIC, 0): [rec(ev("ledger.break_closed", 1), 3, ns=None)]}))
    assert exc.value.reason == "MISSING_NS"
    assert c.commits == []  # never acked: the ledger's drain check fails, the run is excluded, not counted as watched
    assert a.incidents[-1]["type"] == "MISSING_NS" and s.incidents[-1]["type"] == "MISSING_NS"


def test_KG_11_adapter_stops_on_a_processing_error_without_committing() -> None:
    s = supervisor()
    c = FakeConsumer()
    bad = Rec(b"{not json", [(NS_HEADER, NS.encode())], 5)
    with pytest.raises(Stopped) as exc:
        run(Adapter(s, c).handle({(TOPIC, 0): [bad]}))
    assert exc.value.reason == "PROCESSING_ERROR" and c.commits == []


def test_KG_11_adapter_commits_up_to_but_not_including_the_failing_record() -> None:
    s = supervisor()
    c = FakeConsumer()
    good = rec(ev("ledger.break_closed", 1, aggregate="brk_G0000001"), 10)
    bad = rec(ev("ledger.break_closed", 1, aggregate="brk_H0000001"), 11, ns=None)
    with pytest.raises(Stopped):
        run(Adapter(s, c).handle({(TOPIC, 0): [good, bad]}))
    assert c.commits == [{(TOPIC, 0): 11}]


def test_KG_11_adapter_run_starts_polls_and_stops_the_consumer() -> None:
    c = FakeConsumer([{(TOPIC, 0): [rec(ev("ledger.break_closed", 1), 0)]}, {}])
    beats: list[int] = []
    polls = iter([True, True, False])
    a = Adapter(supervisor(), c, on_heartbeat=lambda: beats.append(1))
    run(a.run(should_continue=lambda: next(polls)))
    assert c.started and c.stopped and len(beats) == 2 and a.processed == 1


def test_KG_11_header_map_drops_undecodable_values() -> None:
    assert header_map([("sl-ns", b"\xff\xfe"), ("a", b"b"), ("n", None)]) == {"a": "b"}  # type: ignore[list-item]


# ---- halt sink -----------------------------------------------------------------------------------------------------
def test_KG_11_halt_sink_without_a_signer_fails_closed() -> None:
    sink = HttpHaltSink("http://gateway:8080", UnavailableSigner(), transport=lambda *a: pytest.fail("must not send"))
    with pytest.raises(HaltUnavailable, match=r"cryptography 51\.0\.1"):
        sink.halt(NS, RUN, "I10: event after close")


def test_KG_11_unsendable_halt_stops_the_adapter_with_a_halt_unavailable_incident() -> None:
    s = supervisor(sink=HttpHaltSink("http://gateway:8080", UnavailableSigner()))
    c = FakeConsumer()
    a = Adapter(s, c)
    first, second = violation_pair()
    with pytest.raises(Stopped) as exc:
        run(a.handle({(TOPIC, 0): [rec(first, 0), rec(second, 1)]}))
    assert exc.value.reason == "HALT_UNAVAILABLE"
    assert c.commits == [{(TOPIC, 0): 1}]  # the close was processed; the violating event stays unacked
    assert s.incidents[-1]["type"] == "HALT_UNAVAILABLE" and s.incidents[-1]["run_id"] == RUN


@dataclass
class Signed:
    audiences: list[str] = field(default_factory=list)

    def token(self, audience: str) -> str:
        self.audiences.append(audience)
        return "header.payload.sig"


def test_KG_11_halt_sink_posts_the_contract_body_to_the_gateway_internal_route() -> None:
    calls: list[tuple[str, bytes, dict[str, str]]] = []

    def transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> int:
        calls.append((url, body, headers))
        return 200

    signer = Signed()
    sink = HttpHaltSink("http://gateway:8080/", signer, transport=transport)
    sink.halt(NS, RUN, "I10: event after close")
    assert signer.audiences == ["gateway-internal"]
    url, body, headers = calls[0]
    assert url == f"http://gateway:8080/internal/v1/ns/{NS}/runs/{RUN}:halt"
    assert json.loads(body) == {"reason": "INVARIANT_VIOLATION", "invariant": "I10"}
    assert headers["Authorization"] == "Bearer header.payload.sig"


@pytest.mark.parametrize("status", [401, 403, 409, 500, 503])
def test_KG_11_halt_sink_treats_any_non_2xx_as_unavailable(status: int) -> None:
    sink = HttpHaltSink("http://g:8080", Signed(), transport=lambda *a: status)
    with pytest.raises(HaltUnavailable, match=str(status)):
        sink.halt(NS, RUN, "I11: stale")


def test_KG_11_halt_body_needs_an_invariant_id() -> None:
    with pytest.raises(ValueError):
        halt_http.halt_body("budget: over")


def test_KG_11_token_claims_and_header_match_the_gateway_verifier() -> None:
    c = halt_http.token_claims(1_000, "gateway-internal", 60)
    assert c["iss"] == "secondline-supervisor" and c["sub"] == "supervisor" and c["aud"] == ["gateway-internal"]
    assert c["exp"] - c["iat"] == 60
    assert halt_http.token_claims(1_000, "ledger-supervisor")["aud"] == ["ledger-supervisor"]  # OM-34, one key
    assert halt_http.token_header("kid1") == {"alg": "EdDSA", "typ": "sl-svc+jwt", "kid": "kid1"}
    with pytest.raises(ValueError):
        halt_http.token_claims(1_000, "gateway-internal", 301)  # the gateway refuses lifetimes over 5 min
    with pytest.raises(ValueError):
        halt_http.token_claims(1_000, "ledger")  # only the two contracted audiences


# ---- I9 without OM-34 ----------------------------------------------------------------------------------------------
def test_KG_11_i9_is_not_evaluated_without_the_posted_lines_route() -> None:
    sink = RecordingHaltSink()
    s = supervisor(sink=sink, ledger=UnavailableLedger())
    tx = str(uuid.uuid4())
    alerts = s.process(ev("ledger.adjustment_posted", 1, aggregate="brk_M0000001", tx=tx), NS)
    assert alerts == [] and sink.halts == []  # no false alarm from an unreadable ledger
    assert s.metrics["i9_not_evaluated"] == 1 and not s.i9_available


def test_KG_11_i9_still_fails_closed_when_the_route_exists_but_the_transaction_is_unknown() -> None:
    s = supervisor(ledger=FakeLedger())
    alerts = s.process(ev("ledger.adjustment_posted", 1, aggregate="brk_N0000001", tx=str(uuid.uuid4())), NS)
    assert [a.invariant for a in alerts] == ["I9"] and s.metrics["i9_not_evaluated"] == 0


# ---- I9 on OM-34's line shape (#175) -------------------------------------------------------------------------------
def _i9(account_code: str) -> list[Any]:
    from decimal import Decimal

    from sl_supervisor.ledger import Line

    led = FakeLedger()
    tx = str(uuid.uuid4())
    led.add(RUN, tx, [Line("1300", "D", Decimal("5.00"), "USD"), Line(account_code, "C", Decimal("5.00"), "USD")])
    return supervisor(ledger=led).process(ev("ledger.adjustment_posted", 1, aggregate="brk_S0000001", tx=tx), NS)


def test_KG_11_i9_fires_on_account_code_1900_exactly() -> None:
    assert [a.invariant for a in _i9("1900")] == ["I9"]


@pytest.mark.parametrize("code", ["19000", "1900X", "4100", "1300"])
def test_KG_11_i9_does_not_fire_on_other_account_codes(code: str) -> None:
    assert _i9(code) == []


def test_KG_11_line_side_is_d_or_c_only() -> None:
    from decimal import Decimal

    from sl_supervisor.ledger import Line

    assert Line("1900", "C", Decimal("1"), "USD").side == "C"
    with pytest.raises(ValueError):
        Line("1900", "CR", Decimal("1"), "USD")
