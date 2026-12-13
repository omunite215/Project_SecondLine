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
Stopping leaves the group without a live member, so the ledger's watch reports UNHEALTHY and monitor/full runs are
flagged `supervisor_gap` and excluded (Addendum B/D) until an operator restarts the service.
"""

from __future__ import annotations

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
    """The adapter stopped fail-closed; `reason` is MISSING_NS, HALT_UNAVAILABLE or PROCESSING_ERROR."""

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
                await self.consumer.commit({tp: rec.offset + 1})  # next offset to read, Kafka convention
                self.committed[tp] = rec.offset + 1
                self.processed += 1

    async def run(
        self,
        poll_ms: int = 1000,
        should_continue: Callable[[], bool] = lambda: True,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        await self.consumer.start()
        try:
            while should_continue():
                batch = await self.consumer.getmany(timeout_ms=poll_ms)
                await self.handle(batch)
                self.on_heartbeat()
        finally:
            await self.consumer.stop()
