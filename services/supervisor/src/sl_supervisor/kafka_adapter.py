"""KG-11 S8: the Kafka adapter. Consumes `ledger.events` as consumer group `sl-supervisor` (ADR-014 Addendum D).

For each record: the envelope is the JSON value, the namespace is the `sl-ns` header (Om's decision on #99), and the
headers go to `Supervisor.process` so KG-13 can continue the producer's `traceparent`.

Offsets are committed only after a record was processed (no auto-commit). The ledger's OM-30 watch reads this group's
committed offsets: its end-of-run drain check (`:end-check`, `supervisor_gap`) passes only once every event of the run
was consumed, so committing late or not at all can only exclude a run, never count it as watched.

Fail closed (golden rule 7), never loop on a poison pill and never dead-letter silently:
- a record without `sl-ns` (MissingNamespace): record an alert + incident `MISSING_NS`, do not commit, stop;
- a halt the supervisor cannot send (HaltUnavailable): record an alert + incident `HALT_UNAVAILABLE`, do not commit,
  stop;
- any other processing error (ledger read, gateway 5xx, malformed JSON): do not commit, stop.
- a Kafka client error outside processing (start, poll, commit): stop with `KAFKA_ERROR`.
Stopping leaves the group without a live member, so the ledger's watch reports UNHEALTHY and monitor/full runs are
flagged `supervisor_gap` and excluded (Addendum B/D) until an operator restarts the service.

Restart (review #183 must-fix 1): before polling live, `run` replays the topic from the beginning up to the group's
committed offsets through `Supervisor.replay` (state only, no alert, halt or incident), so a restarted supervisor
knows every break's version history and terminal state. History that can't be read completely (retention truncated
the log, or the reader stalls) stops the service with `REPLAY_ERROR`: a partial rebuild would raise false I12 gaps
or miss I10 violations.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sl_supervisor.events import MissingNamespace
from sl_supervisor.halt_http import HaltUnavailable
from sl_supervisor.supervisor import Supervisor

GROUP = "sl-supervisor"  # fixed by ADR-014 Addendum D; the ledger's KafkaSupervisorWatch.GROUP
TOPIC = "ledger.events"  # the ledger's KafkaOutboxPublisher.TOPIC
NS_HEADER = "sl-ns"


class Record(Protocol):
    topic: str
    partition: int
    offset: int
    value: bytes | None
    headers: Sequence[tuple[str, bytes]]


class Consumer(Protocol):
    """The slice of aiokafka.AIOKafkaConsumer the adapter uses (a fake implements it in tests)."""

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def getmany(self, timeout_ms: int = 0, max_records: int | None = None) -> Mapping[Any, list[Any]]: ...
    async def commit(self, offsets: Mapping[Any, int] | None = None) -> None: ...


class Stopped(RuntimeError):
    """The adapter stopped fail-closed; `reason` is MISSING_NS, HALT_UNAVAILABLE, PROCESSING_ERROR, KAFKA_ERROR or
    REPLAY_ERROR."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def _utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def header_map(headers: Iterable[tuple[str, bytes | None]] | None) -> dict[str, str]:
    """Kafka headers as str → str (last value wins); undecodable values are dropped, never guessed."""
    out: dict[str, str] = {}
    for k, v in headers or ():
        if v is None:
            continue
        try:
            out[k] = v.decode("utf-8")
        except UnicodeDecodeError:
            continue
    return out


@dataclass
class Adapter:
    supervisor: Supervisor
    consumer: Consumer
    tp_factory: Callable[[str, int], Any] = field(default=lambda topic, partition: (topic, partition))
    now: Callable[[], str] = _utcnow
    on_heartbeat: Callable[[], None] = field(default=lambda: None)
    incidents: list[dict[str, Any]] = field(default_factory=list)
    committed: dict[Any, int] = field(default_factory=dict)
    processed: int = 0
    replayed: int = 0

    def _stop(self, reason: str, rec: Record, detail: str, run_id: str | None = None) -> Stopped:
        incident = {
            "type": reason,
            "topic": rec.topic,
            "partition": rec.partition,
            "offset": rec.offset,
            "run_id": run_id,
            "detail": detail,
            "detected_at": self.now(),
        }
        self.incidents.append(incident)
        self.supervisor.incidents.append(dict(incident))  # the same record store as invariant incidents
        return Stopped(reason, detail)

    async def handle(self, records: Mapping[Any, list[Record]]) -> None:
        """Process one poll's records partition by partition, committing after each processed record."""
        for _tp, recs in sorted(records.items(), key=lambda kv: str(kv[0])):
            for rec in recs:
                headers = header_map(rec.headers)
                ns = headers.get(NS_HEADER)
                run_id: str | None = None
                try:
                    envelope = json.loads(rec.value or b"")
                    if not isinstance(envelope, dict):
                        raise ValueError("envelope is not a JSON object")
                    run_id = envelope.get("run_id")
                    self.supervisor.process(envelope, ns, headers)
                except MissingNamespace as exc:
                    raise self._stop("MISSING_NS", rec, str(exc), run_id) from exc
                except HaltUnavailable as exc:
                    raise self._stop("HALT_UNAVAILABLE", rec, str(exc), run_id) from exc
                except Exception as exc:  # fail closed: unacked, stop, redelivered after restart
                    raise self._stop("PROCESSING_ERROR", rec, f"{type(exc).__name__}: {exc}", run_id) from exc
                tp = self.tp_factory(rec.topic, rec.partition)
                try:
                    await self.consumer.commit({tp: rec.offset + 1})  # next offset to read, Kafka convention
                except Exception as exc:  # processed but not committed: redelivered after restart, deduped then
                    raise self._stop("KAFKA_ERROR", rec, f"commit: {type(exc).__name__}", run_id) from exc
                self.committed[tp] = rec.offset + 1
                self.processed += 1

    def rebuild(self, history: Iterable[Record]) -> int:
        """Replay already-committed records into the supervisor's state (no alert, halt or incident)."""
        n = 0
        for rec in sorted(history, key=lambda r: (r.topic, r.partition, r.offset)):
            headers = header_map(rec.headers)
            run_id: str | None = None
            try:
                envelope = json.loads(rec.value or b"")
                if not isinstance(envelope, dict):
                    raise ValueError("envelope is not a JSON object")
                run_id = envelope.get("run_id")
                self.supervisor.replay(envelope, headers.get(NS_HEADER))
            except Exception as exc:
                raise self._stop("REPLAY_ERROR", rec, f"{type(exc).__name__}: {exc}", run_id) from exc
            n += 1
        self.replayed = n
        return n

    def _kafka_stop(self, where: str, exc: BaseException) -> Stopped:
        incident = {"type": "KAFKA_ERROR", "detail": f"{where}: {type(exc).__name__}", "detected_at": self.now()}
        self.incidents.append(incident)
        self.supervisor.incidents.append(dict(incident))
        return Stopped("KAFKA_ERROR", incident["detail"])

    async def run(
        self,
        poll_ms: int = 1000,
        should_continue: Callable[[], bool] = lambda: True,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        history: Callable[[], Awaitable[Iterable[Record]]] | None = None,
    ) -> None:
        try:
            await self.consumer.start()
        except Exception as exc:
            raise self._kafka_stop("start", exc) from exc
        try:
            if history is not None:
                try:
                    past = await history()
                except Stopped:
                    raise
                except Exception as exc:
                    detail = f"{type(exc).__name__}: {exc}"
                    incident = {"type": "REPLAY_ERROR", "detail": detail, "detected_at": self.now()}
                    self.incidents.append(incident)
                    self.supervisor.incidents.append(dict(incident))
                    raise Stopped("REPLAY_ERROR", incident["detail"]) from exc
                self.rebuild(past)
            while should_continue():
                try:
                    batch = await self.consumer.getmany(timeout_ms=poll_ms)
                except Exception as exc:
                    raise self._kafka_stop("poll", exc) from exc
                await self.handle(batch)
                self.on_heartbeat()
        finally:
            with contextlib.suppress(Exception):  # stopping is best effort; the stop reason above is what's reported
                await self.consumer.stop()


class HistoryConsumer(Protocol):
    """The slice of a group-less aiokafka consumer the history reader uses (a fake implements it in tests)."""

    async def getmany(self, *partitions: Any, timeout_ms: int = 0) -> Mapping[Any, list[Any]]: ...


async def read_history(
    reader: HistoryConsumer, ends: Mapping[Any, int], starts: Mapping[Any, int], max_idle_polls: int = 10
) -> list[Any]:
    """Every record with offset < ends[tp] (the group's committed offset), read from offset 0. Fails closed: a log
    whose start offset is > 0 (retention dropped history) or a reader that stops returning records before reaching
    the end raises, because a partial rebuild would mis-state I10/I12."""
    for tp, start in starts.items():
        if ends.get(tp, 0) > 0 and start > 0:
            raise RuntimeError(f"history of {tp} starts at offset {start}: retention truncated it; state can't rebuild")
    pending = {tp for tp, end in ends.items() if end > 0}
    out: list[Any] = []
    idle = 0
    while pending:
        batch = await reader.getmany(*sorted(pending, key=str), timeout_ms=1000)
        got = False
        for tp, recs in batch.items():
            for r in recs:
                if tp in pending and r.offset < ends[tp]:
                    out.append(r)
                    got = True
                if r.offset >= ends[tp] - 1:
                    pending.discard(tp)
        idle = 0 if got else idle + 1
        if pending and idle >= max_idle_polls:
            raise RuntimeError(f"history read stalled before the committed offsets of {sorted(map(str, pending))}")
    return out
