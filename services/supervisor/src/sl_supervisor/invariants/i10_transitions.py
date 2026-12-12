"""I10 valid cross-action transitions per break (§8, §15 family 1/3; KG-11 S4). Sticky: once a break has had an
invalid transition it stays violated (a later valid step doesn't undo a committed wrong one, ADR-004).

Rule (review #58 items 1-2, matching what OM-08 #96 commits): a break is *terminal* once it is closed (a
`break_closed`, or any mutation: every OM-08 mutation resolves the break) or escalated. The ledger refuses any
action on a RESOLVED or ESCALATED break (STATE_CONFLICT), so **any event after a terminal one is a violation**:
something bypassed that refusal. A close from a fresh or CLASSIFIED break (CLASSIFY NO_BREAK), a mutation from a
fresh or CLASSIFIED break, and re-classification are all legitimate.

EXPLORATORY (review #58 item 3): after an escalation, an event by an allowlisted human actor (`usr_…`) is treated
as the human resolution. That path is unreachable today, because OM-08's outbox attributes every event to the
run's agent_id and nothing acts after an escalation. It waits for a future human-action event. Any other actor
(fail closed) after an escalation, and anyone after a close, is a violation."""

from __future__ import annotations

from sl_supervisor.events import CLOSED, ESCALATED, MUTATIONS, Event
from sl_supervisor.invariants import Status
from sl_supervisor.state import RunState


def check(e: Event, st: RunState) -> list[Status]:
    b = st.brk(e.aggregate_id)
    why = ""
    human_resolution = b.escalated and not b.closed and not e.by_agent  # EXPLORATORY, see module docstring
    if (b.closed or b.escalated) and not human_resolution:
        why = f"{e.event_type} after the break was " + ("closed" if b.closed else "escalated")
    b.mutated |= e.event_type in MUTATIONS
    b.escalated |= e.event_type == ESCALATED
    b.closed |= e.event_type == CLOSED or e.event_type in MUTATIONS
    if why:
        b.transition_violation = why
    return [Status("I10", e.aggregate_id, bool(b.transition_violation), b.transition_violation)]
