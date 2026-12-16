"""`python -m sl_supervisor`: the KG-11 service (S8). Consumes `ledger.events` as group `sl-supervisor`, runs I10–I12
and I9 (via OM-34's posted-lines route once a token signer exists; NOT_EVALUATED until then), and asks the gateway to
halt on a violation.

Environment (no secrets are read from the environment; the signing key is a mounted file):
  SL_KAFKA_BOOTSTRAP           e.g. kafka:29092 (required)
  SL_GATEWAY_URL               e.g. http://gateway:8080 (required)
  SL_SUPERVISOR_CONDITION      off | monitor | full (default full: the gateway applies a supervisor halt only in
                               monitor/full runs, ADR-014, so the service always asks and the gateway decides)
  SL_SUPERVISOR_HEARTBEAT      heartbeat file touched after every poll (default /tmp/sl-supervisor.alive)
  SL_SUPERVISOR_JWK_PATH       the supervisor's private Ed25519 signing JWK (mounted file; ADR-014 Addendum G). Missing
                               or unusable: halts fail closed and I9 stays NOT_EVALUATED
  SL_LEDGER_SUPERVISOR_URL     the ledger's OM-34 supervisor realm, e.g. http://ledger:8081 (#175). Unset: no
                               posted-lines reader at all
  SL_SUPERVISOR_I9             must be `not_evaluated` whenever I9 can't run (no SL_LEDGER_SUPERVISOR_URL, or no
                               approved token signer yet: cryptography passes the 14-day rule on 2026-12-18): the
                               service refuses to start otherwise (review #183 must-fix 3), so running without I9 is
                               an explicit, logged choice, never a silent one

Exit codes: 0 stopped by signal · 2 configuration refused · 3 stopped fail-closed (MISSING_NS, HALT_UNAVAILABLE,
PROCESSING_ERROR, KAFKA_ERROR, REPLAY_ERROR, or any unexpected error).
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sl_supervisor.halt_http import HttpHaltSink, load_signer
from sl_supervisor.kafka_adapter import GROUP, TOPIC, Adapter, Stopped, read_history
from sl_supervisor.ledger import HttpLedgerReader, LedgerReader, UnavailableLedger
from sl_supervisor.obs import Telemetry, configure
from sl_supervisor.supervisor import Supervisor

I9_LABEL = "not_evaluated"


def _required(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        print(f"sl-supervisor: {name} is required", file=sys.stderr)
        raise SystemExit(2)
    return v


def _log(record: dict[str, Any]) -> None:
    print(json.dumps(record), flush=True)


def build_supervisor(
    env: Mapping[str, str], gateway: str, condition: str, telemetry: Telemetry | None = None
) -> Supervisor:
    """I9 reads OM-34's posted-lines route (#175) through HttpLedgerReader when SL_LEDGER_SUPERVISOR_URL is set. While
    I9 can't run (no URL, or no approved signer) the service refuses to start unless the operator set
    SL_SUPERVISOR_I9=not_evaluated, and says so at startup (review #183 must-fix 3)."""
    signer = load_signer(env.get("SL_SUPERVISOR_JWK_PATH", "").strip() or None)  # ADR-014 Addendum G
    url = env.get("SL_LEDGER_SUPERVISOR_URL", "").strip()
    ledger: LedgerReader = HttpLedgerReader(url, signer, log=_log) if url else UnavailableLedger()
    i9_runs = getattr(ledger, "available", True) is not False
    if not i9_runs and env.get("SL_SUPERVISOR_I9", "").strip() != I9_LABEL:
        print(
            f"sl-supervisor: I9 cannot run ({getattr(ledger, 'reason', '')}); "
            f"set SL_SUPERVISOR_I9={I9_LABEL} to start without it",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return Supervisor(ledger, HttpHaltSink(gateway, signer), condition=condition, telemetry=telemetry, log=_log)


async def _kafka_history(bootstrap: str, group: Any) -> list[Any]:
    """Every record of `ledger.events` below the group's committed offsets, from a group-less reader."""
    from aiokafka import AIOKafkaConsumer, TopicPartition  # type: ignore[import-untyped]

    reader = AIOKafkaConsumer(bootstrap_servers=bootstrap, group_id=None, enable_auto_commit=False)
    await reader.start()
    try:
        await reader.topics()  # fetch metadata
        parts = reader.partitions_for_topic(TOPIC) or set()
        tps = [TopicPartition(TOPIC, p) for p in sorted(parts)]
        if not tps:
            return []
        reader.assign(tps)
        ends = {tp: (await group.committed(tp)) or 0 for tp in tps}
        starts = await reader.beginning_offsets(tps)
        await reader.seek_to_beginning(*tps)
        return await read_history(reader, ends, starts)
    finally:
        await reader.stop()


async def _main() -> int:
    from aiokafka import AIOKafkaConsumer, TopicPartition  # type: ignore[import-untyped]

    bootstrap = _required("SL_KAFKA_BOOTSTRAP")
    gateway = _required("SL_GATEWAY_URL")
    condition = os.environ.get("SL_SUPERVISOR_CONDITION", "full")
    heartbeat = Path(os.environ.get("SL_SUPERVISOR_HEARTBEAT", "/tmp/sl-supervisor.alive"))  # noqa: S108

    sup = build_supervisor(os.environ, gateway, condition, telemetry=configure())
    consumer = AIOKafkaConsumer(
        TOPIC, bootstrap_servers=bootstrap, group_id=GROUP, enable_auto_commit=False, auto_offset_reset="earliest"
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    adapter = Adapter(sup, consumer, tp_factory=TopicPartition, on_heartbeat=heartbeat.touch)
    beats: asyncio.Task[int] | None = None
    ledger_url = os.environ.get("SL_LEDGER_SUPERVISOR_URL", "").strip()
    if ledger_url:  # OM-35 step 4: the I9 heartbeat the ledger's :end-check observes
        from datetime import UTC, datetime

        from sl_supervisor.heartbeat import HeartbeatPoster, I9Mode, run_heartbeat

        mode = I9Mode()
        jwk = os.environ.get("SL_SUPERVISOR_JWK_PATH", "").strip() or None
        poster = HeartbeatPoster(ledger_url, load_signer(jwk), log=_log)  # the same mounted supervisor key
        beats = asyncio.create_task(
            run_heartbeat(
                poster,
                lambda: mode.next(sup.i9_available, int(sup.metrics["i9_not_evaluated"])),
                stop,
                datetime.now(UTC),
            )
        )
    print(
        json.dumps(
            {
                "event": "start",
                "group": GROUP,
                "topic": TOPIC,
                "condition": condition,
                "i9": "LIVE" if sup.i9_available else "NOT_EVALUATED",
                "i9_label": I9_LABEL,
            }
        ),
        flush=True,
    )
    try:
        await adapter.run(
            should_continue=lambda: not stop.is_set(), history=lambda: _kafka_history(bootstrap, consumer)
        )
        _log({"event": "replayed", "records": adapter.replayed})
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
    except Exception as exc:  # anything else: structured, fail closed (no traceback-as-exit-1)
        print(
            json.dumps({"event": "stopped_fail_closed", "reason": "UNEXPECTED", "detail": type(exc).__name__}),
            file=sys.stderr,
            flush=True,
        )
        return 3
    finally:
        stop.set()
        if beats is not None:
            await beats
    print(json.dumps({"event": "stop", "processed": adapter.processed, "alerts": sup.metrics["alerts"]}), flush=True)
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
