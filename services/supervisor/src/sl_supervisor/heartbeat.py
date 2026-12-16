"""OM-35 step 4 (KG-11): the supervisor's I9 heartbeat. Every 5 s it POSTs `{ledger}/supervisor/v1/heartbeat`
(runs/supervisor_heartbeat.schema.json, contracts 2.23.0) with its `ledger-supervisor` token. `i9_mode` is `live`
only while the I9 reader is available and no mutation went unchecked since the previous beat; otherwise
`not_evaluated`. A failed POST is logged and the loop goes on: the ledger reads a missed beat as not live after 15 s,
so a broken heartbeat fails closed on the ledger side (i9_unobserved), never open."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sl_supervisor.halt_http import LEDGER_AUDIENCE, SignerUnavailable, TokenSigner, Transport, _urllib_post

INTERVAL_S = 5.0
GROUP = "sl-supervisor"
ROUTE = "/supervisor/v1/heartbeat"


def utc_ms(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def heartbeat_body(i9_mode: str, started_at: datetime, sent_at: datetime) -> dict[str, str]:
    if i9_mode not in ("live", "not_evaluated"):
        raise ValueError("i9_mode must be live or not_evaluated")
    return {"i9_mode": i9_mode, "consumer_group": GROUP, "started_at": utc_ms(started_at), "sent_at": utc_ms(sent_at)}


@dataclass
class I9Mode:
    """live iff the reader is available and the not-evaluated counter didn't move since the last beat."""

    last_unchecked: int | None = None

    def next(self, i9_available: bool, unchecked: int) -> str:
        moved = self.last_unchecked is not None and unchecked != self.last_unchecked
        self.last_unchecked = unchecked
        return "live" if i9_available and not moved else "not_evaluated"


@dataclass
class HeartbeatPoster:
    base_url: str
    signer: TokenSigner
    transport: Transport = _urllib_post
    timeout_s: float = 3.0
    log: Callable[[dict[str, Any]], None] = field(default=lambda _rec: None)

    def send(self, body: dict[str, str]) -> int:
        try:
            token = self.signer.token(LEDGER_AUDIENCE)
        except SignerUnavailable:
            self.log({"event": "heartbeat_not_sent", "reason": "no_signer"})
            return 0
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            answer = self.transport(
                self.base_url.rstrip("/") + ROUTE, json.dumps(body).encode(), headers, self.timeout_s
            )
            status = answer[0] if isinstance(answer, tuple) else answer
        except Exception as e:  # transport: logged, never fatal (the ledger fails closed on a missed beat)
            self.log({"event": "heartbeat_not_sent", "reason": type(e).__name__})
            return 0
        if status != 204:
            self.log({"event": "heartbeat_refused", "status": status})
        return status


async def run_heartbeat(
    poster: HeartbeatPoster,
    mode_now: Callable[[], str],
    stop: asyncio.Event,
    started_at: datetime,
    interval_s: float = INTERVAL_S,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """Beat until `stop` is set; returns how many beats were sent."""
    loop = asyncio.get_running_loop()
    sent = 0
    while not stop.is_set():
        body = heartbeat_body(mode_now(), started_at, clock())
        await loop.run_in_executor(None, poster.send, body)
        sent += 1
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval_s)
    return sent
