"""Ledger event envelope (packages/contracts/events/envelope.schema.json) as the supervisor reads it (KG-11)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

# KG-11 S2: the event types the monitors key on, exactly what OM-08 (#96, ActionExecutor.eventType) commits.
# Every mutation ends the break RESOLVED; CLASSIFY NO_BREAK commits as `break_closed`, other CLASSIFYs as
# `break_classified`; ESCALATE as `break_escalated`.
MUTATIONS = frozenset({"ledger.adjustment_posted", "ledger.booking_corrected", "ledger.corporate_action_applied"})
CLASSIFIED, ESCALATED, CLOSED = "ledger.break_classified", "ledger.break_escalated", "ledger.break_closed"
HUMAN_ACTOR_PREFIXES = ("usr_",)  # approvers / operators; everything else is treated as the agent
EVENT_TYPES = MUTATIONS | {CLASSIFIED, ESCALATED, CLOSED}
_REQUIRED = (
    "event_id",
    "run_id",
    "actor_id",
    "event_type",
    "occurred_at",
    "committed_at",
    "aggregate_id",
    "aggregate_version",
)


class MissingNamespace(ValueError):
    """The Kafka record carried no `sl-ns` header (Om's decision on #99: ns is header-only, never in the envelope).

    Raised before any state change and identically on every redelivery, so the S8 adapter must not loop on it: it
    counts `supervisor.missing_ns`, records an alert + `MISSING_NS` incident and STOPS without committing (Kunal's
    decision on #126/#183: no dead-letter queue). The group then has no live member, so monitor/full runs are flagged
    `supervisor_gap` and excluded (ADR-014 Addendum B/D) until an operator fixes the producer and restarts.
    """


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass(frozen=True)
class Event:
    event_id: str
    run_id: str
    actor_id: str
    event_type: str
    occurred_at: str
    committed_at: str
    aggregate_id: str
    aggregate_version: int
    transaction_id: str | None

    @classmethod
    def from_envelope(cls, e: dict[str, Any]) -> Event:
        missing = [k for k in _REQUIRED if k not in e]
        if missing:
            raise ValueError(f"envelope missing {missing}")
        return cls(
            e["event_id"],
            e["run_id"],
            e["actor_id"],
            e["event_type"],
            e["occurred_at"],
            e["committed_at"],
            e["aggregate_id"],
            int(e["aggregate_version"]),
            e.get("transaction_id"),
        )

    @property
    def by_agent(self) -> bool:
        # Fail closed (review #58 finding 1): only allowlisted human actors are exempt; any other prefix,
        # including a service/gateway key, counts as the agent. OM-13 confirms the prefixes (plan S2).
        return not self.actor_id.startswith(HUMAN_ACTOR_PREFIXES)


def read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Sample-event source (KG-11 S8); the Kafka adapter arrives with OM-13."""
    with path.open() as f:
        for line in f:
            if line.strip():
                yield json.loads(line)
