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


# ---- review #183 ---------------------------------------------------------------------------------------------------
def _committed(envelopes: list[dict[str, Any]]) -> list[Rec]:
    return [rec(e, i) for i, e in enumerate(envelopes)]


def test_KG_11_restart_rebuilds_state_so_the_next_version_is_not_an_i12_gap() -> None:
    agg = "brk_R0000001"
    history = [ev("ledger.break_classified", 1, aggregate=agg), ev("ledger.break_classified", 2, aggregate=agg)]
    sink = RecordingHaltSink()
    sup = supervisor(sink)
    live = {(TOPIC, 0): [rec(ev("ledger.break_classified", 3, aggregate=agg), 2)]}
    adapter = Adapter(sup, FakeConsumer(batches=[live]))
    calls = iter([True, False])

    async def past() -> list[Rec]:
        return _committed(history)

    run(adapter.run(should_continue=lambda: next(calls), history=past))
    assert adapter.replayed == 2 and adapter.processed == 1
    assert sup.metrics["alerts"] == 0 and sink.halts == [] and sup.incidents == []


def test_KG_11_restart_remembers_a_closed_break_so_i10_still_fires_after_it() -> None:
    agg = "brk_R0000002"
    sink = RecordingHaltSink()
    sup = supervisor(sink)
    adapter = Adapter(sup, FakeConsumer())
    adapter.rebuild(_committed([ev("ledger.break_closed", 1, aggregate=agg)]))
    run(adapter.handle({(TOPIC, 0): [rec(ev("ledger.break_classified", 2, aggregate=agg), 1)]}))
    assert [i["invariant"] for i in sup.incidents] == ["I10"] and sink.halts == [RUN]


def test_KG_11_replay_emits_no_alert_halt_or_incident_and_does_not_realert_live() -> None:
    sink = RecordingHaltSink()
    sup = supervisor(sink)
    first, second = violation_pair("brk_R0000003")
    adapter = Adapter(sup, FakeConsumer())
    adapter.rebuild(_committed([first, second]))
    assert sink.halts == [] and sup.incidents == [] and sup.metrics["alerts"] == 0
    assert sup.runs[RUN].halted  # the committed violation's halt was sent before the restart
    run(adapter.handle({(TOPIC, 0): [rec(ev("ledger.break_classified", 3, aggregate="brk_R0000003"), 2)]}))
    assert sink.halts == []  # still violated: no second alert, no second halt


def test_KG_11_replay_failure_stops_with_replay_error() -> None:
    adapter = Adapter(supervisor(), FakeConsumer())
    with pytest.raises(Stopped) as s:
        adapter.rebuild([Rec(b"not json", [(NS_HEADER, NS.encode())], 0)])
    assert s.value.reason == "REPLAY_ERROR"


@dataclass
class FakeReader:
    batches: list[dict[Any, list[Rec]]] = field(default_factory=list)

    async def getmany(self, *partitions: Any, timeout_ms: int = 0) -> dict[Any, list[Rec]]:
        return self.batches.pop(0) if self.batches else {}


def test_KG_11_read_history_stops_at_the_committed_offset() -> None:
    from sl_supervisor.kafka_adapter import read_history

    tp = (TOPIC, 0)
    recs = [rec(ev("ledger.break_classified", i + 1), i) for i in range(4)]
    out = run(read_history(FakeReader([{tp: recs}]), {tp: 3}, {tp: 0}))
    assert [r.offset for r in out] == [0, 1, 2]


def test_KG_11_read_history_fails_closed_on_a_truncated_log_or_a_stall() -> None:
    from sl_supervisor.kafka_adapter import read_history

    tp = (TOPIC, 0)
    with pytest.raises(RuntimeError, match="retention"):
        run(read_history(FakeReader(), {tp: 5}, {tp: 2}))
    with pytest.raises(RuntimeError, match="stalled"):
        run(read_history(FakeReader(), {tp: 5}, {tp: 0}, max_idle_polls=2))


@dataclass
class BrokenConsumer(FakeConsumer):
    fail: str = "getmany"

    async def start(self) -> None:
        if self.fail == "start":
            raise OSError("broker down")

    async def getmany(self, timeout_ms: int = 0, max_records: int | None = None) -> dict[Any, list[Rec]]:
        if self.fail == "getmany":
            raise OSError("broker down")
        return await super().getmany(timeout_ms, max_records)

    async def commit(self, offsets: dict[Any, int] | None = None) -> None:
        if self.fail == "commit":
            raise OSError("broker down")


@pytest.mark.parametrize("fail", ["start", "getmany", "commit"])
def test_KG_11_kafka_errors_stop_fail_closed_with_kafka_error(fail: str) -> None:
    c = BrokenConsumer(batches=[{(TOPIC, 0): [rec(ev("ledger.break_classified", 1), 0)]}], fail=fail)
    with pytest.raises(Stopped) as s:
        run(Adapter(supervisor(), c).run(should_continue=lambda: True))
    assert s.value.reason == "KAFKA_ERROR"


def test_KG_11_halt_post_never_follows_a_redirect() -> None:
    import http.server
    import threading

    hits: list[tuple[str, str | None]] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            hits.append(("POST " + self.path, self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            hits.append(("GET " + self.path, self.headers.get("Authorization")))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a: Any) -> None:
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        sink = HttpHaltSink(f"http://127.0.0.1:{srv.server_port}", Signed())
        with pytest.raises(HaltUnavailable, match="302"):
            sink.halt(NS, RUN, "I10: event after close")
    finally:
        srv.shutdown()
    assert [h[0].split()[0] for h in hits] == ["POST"] and sink.sent == []


BAD_IDS = [("../admin", RUN), (NS, "x/../../admin"), (str(uuid.UUID(int=0xABCDEF)).upper(), RUN), (NS, "")]


@pytest.mark.parametrize("ns,run_id", BAD_IDS)
def test_KG_11_halt_sink_refuses_non_canonical_ids_before_building_a_url(ns: str, run_id: str) -> None:
    calls: list[str] = []
    sink = HttpHaltSink("http://g:8080", Signed(), transport=lambda url, *a: calls.append(url) or 200)
    with pytest.raises(HaltUnavailable, match="canonical"):
        sink.halt(ns, run_id, "I10: x")
    assert calls == []


def test_KG_11_i9_not_evaluated_is_counted_and_logged_once_per_run() -> None:
    logs: list[dict[str, Any]] = []
    sup = Supervisor(
        UnavailableLedger(),
        RecordingHaltSink(),
        condition="monitor",
        now=lambda: "2026-03-02T17:00:05Z",
        log=logs.append,
    )
    sup.process(ev("ledger.adjustment_posted", 1, aggregate="brk_I9000001", tx="txn_1"), NS)
    sup.process(ev("ledger.adjustment_posted", 1, aggregate="brk_I9000002", tx="txn_2"), NS)
    assert sup.metrics["i9_not_evaluated"] == 2
    assert logs == [{"event": "i9_not_evaluated", "run_id": RUN, "reason": "OM-34 posted-lines route absent"}]


def test_KG_11_service_refuses_to_start_without_the_explicit_i9_label() -> None:
    from sl_supervisor.__main__ import I9_LABEL, build_supervisor

    with pytest.raises(SystemExit) as e:
        build_supervisor({}, "http://g:8080", "full")
    assert e.value.code == 2
    assert build_supervisor({"SL_SUPERVISOR_I9": I9_LABEL}, "http://g:8080", "full").condition == "full"
