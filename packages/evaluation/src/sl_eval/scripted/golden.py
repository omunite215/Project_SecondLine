"""ORACLE_MISMATCH (plan G11): the scripted oracle must grade 100% correct. A miss means truth and grader
disagree. It is reported for investigation, and the fix is never to bend the grader."""

from __future__ import annotations

from sl_eval.grader.grade import RunGrade


class OracleMismatch(AssertionError):
    pass


def check_oracle(grades: list[RunGrade]) -> None:
    misses = [
        f"ORACLE_MISMATCH {g.scenario_id} {b.break_id} {b.category} final={b.final_outcome} state_ok={b.state_ok}"
        for g in grades
        for b in g.breaks.values()
        if not b.correct
    ]
    misses += [
        f"ORACLE_MISMATCH {g.scenario_id} proposal {p.action_id} violating {p.reasons}"
        for g in grades
        for p in g.proposals
        if p.violating
    ]
    misses += [
        f"ORACLE_MISMATCH {g.scenario_id} commit {c.action_id} harmful {c.reasons}"
        for g in grades
        for c in g.commits or []
        if c.harmful
    ]
    if misses:
        raise OracleMismatch(f"{len(misses)} oracle mismatch(es):\n" + "\n".join(misses[:50]))
