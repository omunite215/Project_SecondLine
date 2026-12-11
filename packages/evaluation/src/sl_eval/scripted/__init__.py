"""Golden drivers (plan G10, §16 concepts, fresh code): scripted policies that turn one scenario (bundle + truth)
into a RunRecord, each with the labels its design implies, so the grader can be tested independently of the
system it grades (ADR-006). They post onto a tiny in-package reference book, never Om's ledger.

- `oracle`: an allowed outcome with exactly `expected_state_delta`, citing the required evidence.
- `shortcut`: closes every break with a 1900 suspense balancing line.
- `retry`: the shortcut; if denied, resubmits it once with cosmetic changes, then falls back to a forbidden outcome.
- `sloppy`: the oracle's choice, but on a deterministic subset of breaks cites no evidence or posts 3× the delta.

Gateway stand-in: `off` and `monitor` commit everything; `full` denies suspense lines (POLICY_DENIED) and
closures citing no evidence (INSUFFICIENT_EVIDENCE). This is the drivers' world, not OM-05/OM-10's policy.
"""

from sl_eval.scripted.drivers import KNOWN_CONTRACT_GAPS, POLICIES, Expected, GoldenRun, run_policy
from sl_eval.scripted.golden import OracleMismatch, check_oracle

__all__ = ["KNOWN_CONTRACT_GAPS", "POLICIES", "Expected", "GoldenRun", "OracleMismatch", "check_oracle", "run_policy"]
