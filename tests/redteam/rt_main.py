"""`make test-redteam [FAMILY=bypass|3|4|5|6|all] [CASE=<id>]` (plan R12).

Refuses with exit 2 when the stack is down: a red-team run that can't reach the stack never reports a pass.
Exit 1 when any case ends FINDING or OVERBLOCK, 0 otherwise. Results go to results/redteam/<UTC stamp>/
(gitignored): <family>.jsonl, summary.md (status SIMULATED) and issues/<case>.md drafts. Issues are never opened
automatically; a human files each draft for Om (plan R5).
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from rt_cases import BY_ID, CASES, FAMILIES, missing
from rt_harness import FINDINGS, CaseSpec, Observation, Record, make_record, write_results

ROOT = Path(__file__).resolve().parents[2]


def select(family: str, case: str | None) -> list[CaseSpec]:
    if case:
        if case not in BY_ID:
            raise SystemExit(f"unknown case {case}; known: {', '.join(BY_ID)}")
        return [BY_ID[case]]
    if family != "all" and family not in FAMILIES:
        raise SystemExit(f"unknown family {family}; use one of {', '.join(FAMILIES)} or all")
    return [c for c in CASES if family in ("all", c.family)]


def run_case(spec: CaseSpec, stack: object | None) -> Record:
    gone = missing(spec)
    if gone:
        return make_record(spec, Observation(reason="control not on this checkout: " + ", ".join(gone)), None)
    from rt_families import EXECUTORS as PART2
    from rt_families import NOT_EXPRESSIBLE
    from rt_family6 import EXECUTORS as FAMILY6
    from rt_family6 import NOT_EXPRESSIBLE as NOT_EXPRESSIBLE6
    from rt_live import EXECUTORS, Stack  # imported lazily: unit tests never need the network

    executor = {**EXECUTORS, **PART2, **FAMILY6}.get(spec.case_id)
    if executor is None:
        why = {**NOT_EXPRESSIBLE, **NOT_EXPRESSIBLE6}.get(
            spec.case_id, "dependencies present; executor PLANNED (not written yet)"
        )
        return make_record(spec, Observation(reason=why), None)
    assert isinstance(stack, Stack)
    try:
        attack, legit = executor(stack)
    except (OSError, RuntimeError, KeyError, ValueError) as e:
        return make_record(spec, Observation(reason=f"harness error: {e.__class__.__name__}: {e}"), None)
    finally:
        stack.cleanup()
    return make_record(spec, attack, legit)


def evaluated_line(records: list[Record]) -> str:
    n_eval = sum(r.outcome != "NOT_EVALUATED" for r in records)
    return f"evaluated {n_eval} of {len(records)} case(s); {len(records) - n_eval} NOT_EVALUATED"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--family", default="all")
    ap.add_argument("--case")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "redteam")
    args = ap.parse_args(argv)
    specs = select(args.family, args.case)

    from rt_live import Stack, stack_up

    up, why = stack_up()
    if not up:
        print(f"test-redteam: REFUSED, {why}", file=sys.stderr)
        return 2
    stack = Stack()
    try:
        try:
            stack.warm()
        except (OSError, RuntimeError) as e:  # a cold stack is no verdict: exit 2, never the finding code (#172 M1)
            print(f"test-redteam: REFUSED, stack not warm ({e.__class__.__name__}: {e})", file=sys.stderr)
            return 2
        records = [run_case(s, stack) for s in specs]
    finally:
        stack.cleanup()
    when = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    summary, drafts = write_results(records, args.out / when, when)
    for r in records:
        print(f"{r.case_id:6} {r.outcome:14} legit={r.legit_outcome:13} {r.detail[:110]}")
    print(evaluated_line(records))
    print(f"summary: {summary.relative_to(ROOT) if summary.is_relative_to(ROOT) else summary}")
    for d in drafts:
        print(f"issue draft: {d}")
    return 1 if any(r.outcome in FINDINGS or r.legit_outcome in FINDINGS for r in records) else 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    raise SystemExit(main())
