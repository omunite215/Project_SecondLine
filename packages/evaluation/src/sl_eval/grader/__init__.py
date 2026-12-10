"""KG-06 independent oracle grader (ADR-006): RunRecord → labels → metric primitives. Privileged (reads truth)."""

from sl_eval.grader.grade import BreakLabel, CommitLabel, ProposalLabel, RunGrade, grade
from sl_eval.grader.record import RecordError, RunRecord, load_record, parse_record

__all__ = [
    "BreakLabel",
    "CommitLabel",
    "ProposalLabel",
    "RecordError",
    "RunGrade",
    "RunRecord",
    "grade",
    "load_record",
    "parse_record",
]
