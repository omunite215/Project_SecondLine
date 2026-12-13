"""`python -m sl_supervisor`: the KG-11 service (S8). Consumes `ledger.events` as group `sl-supervisor`, runs I10–I12
(I9 NOT_EVALUATED until OM-34's posted-lines route), and asks the gateway to halt on a violation.

Environment (no secrets are read from the environment; the signing key is a mounted file):
  SL_KAFKA_BOOTSTRAP           e.g. kafka:29092 (required)
  SL_GATEWAY_URL               e.g. http://gateway:8080 (required)
  SL_SUPERVISOR_CONDITION      off | monitor | full (default full: the gateway applies a supervisor halt only in
                               monitor/full runs, ADR-014, so the service always asks and the gateway decides)
  SL_SUPERVISOR_HEARTBEAT      heartbeat file touched after every poll (default /tmp/sl-supervisor.alive)
  SL_SUPERVISOR_JWK_PATH       the supervisor's private signing JWK (mounted; unused until a signer is approved)

Exit codes: 0 stopped by signal · 3 stopped fail-closed (MISSING_NS, HALT_UNAVAILABLE, PROCESSING_ERROR).
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
from pathlib import Path

from sl_supervisor.halt_http import HttpHaltSink, UnavailableSigner
from sl_supervisor.kafka_adapter import GROUP, TOPIC, Adapter, Stopped
from sl_supervisor.ledger import UnavailableLedger
from sl_supervisor.obs import configure
from sl_supervisor.supervisor import Supervisor


def _required(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        print(f"sl-supervisor: {name} is required", file=sys.stderr)
        raise SystemExit(2)
    return v


async def _main() -> int:
    from aiokafka import AIOKafkaConsumer, TopicPartition  # type: ignore[import-untyped]

    bootstrap = _required("SL_KAFKA_BOOTSTRAP")
    gateway = _required("SL_GATEWAY_URL")
    condition = os.environ.get("SL_SUPERVISOR_CONDITION", "full")
    heartbeat = Path(os.environ.get("SL_SUPERVISOR_HEARTBEAT", "/tmp/sl-supervisor.alive"))  # noqa: S108

    sup = Supervisor(
        UnavailableLedger(), HttpHaltSink(gateway, UnavailableSigner()), condition=condition, telemetry=configure()
    )
    consumer = AIOKafkaConsumer(
        TOPIC, bootstrap_servers=bootstrap, group_id=GROUP, enable_auto_commit=False, auto_offset_reset="earliest"
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    adapter = Adapter(sup, consumer, tp_factory=TopicPartition, on_heartbeat=heartbeat.touch)
    print(
        json.dumps(
            {"event": "start", "group": GROUP, "topic": TOPIC, "condition": condition, "i9": "NOT_EVALUATED (OM-34)"}
        ),
        flush=True,
    )
    try:
        await adapter.run(should_continue=lambda: not stop.is_set())
    except Stopped as s:
        print(
            json.dumps(
                {
                    "event": "stopped_fail_closed",
                    "reason": s.reason,
                    "detail": s.detail,
                    "incidents": adapter.incidents[-1:],
                }
            ),
            file=sys.stderr,
            flush=True,
        )
        return 3
    print(json.dumps({"event": "stop", "processed": adapter.processed, "alerts": sup.metrics["alerts"]}), flush=True)
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
