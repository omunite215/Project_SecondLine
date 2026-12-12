"""OM-18 §12 REQ-012 T-SWE-05: the chaos matrix names every §12 row with an expected state, and every test it cites
exists in the service's test sources (a row without tests must say whose gap it is)."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROWS = yaml.safe_load((ROOT / "tests/chaos/matrix.yaml").read_text())["rows"]

# The §12 chaos/failure matrix, row by row (docs/spec/sections/12-outbox-audit-replay-concurrency-and.md).
SPEC_ROWS = {
    "restart_between_commit_and_publish", "duplicate_publishing", "consumer_outage_backlog", "delayed_reordered_messages",
    "redis_outage", "opa_unavailable", "approval_expiration", "version_race", "model_timeout",
    "concurrent_duplicate_submissions", "network_partition", "invalid_tool_schemas", "partial_ui_disconnection",
    "kill_switch_after_commit",
}


class Matrix(unittest.TestCase):
    def test_OM_18_every_spec_row_once(self):
        ids = [r["id"] for r in ROWS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), SPEC_ROWS)

    def test_OM_18_rows_say_expected_state_and_fail_closed_behaviour(self):
        for r in ROWS:
            self.assertIn(r["expected"], {"allowed", "denied", "recovery"}, r["id"])
            self.assertTrue(r["high_risk_write_fails_closed"].strip(), r["id"])
            if not r["tests"]:
                self.assertRegex(r.get("gap", ""), r"\b(KG|OM|SH)-\d+", f"{r['id']}: a row without tests names the owning card")

    def test_OM_18_cited_tests_exist(self):
        for r in ROWS:
            for t in r["tests"]:
                svc, ref = t.split(":", 1)
                cls, method = ref.split(".")
                files = list((ROOT / f"services/{svc}/src/test/java").rglob(f"{cls}.java"))
                self.assertEqual(len(files), 1, t)
                self.assertRegex(files[0].read_text(), rf"void {re.escape(method)}\(", t)

    def test_OM_18_results_are_labelled_simulated_and_make_target_is_wired(self):
        self.assertIn("python3 scripts/chaos_report.py", (ROOT / "Makefile").read_text())
        report = ROOT / "docs/chaos-results.md"
        if report.exists():
            text = report.read_text()
            self.assertIn("SIMULATED", text)
            self.assertNotRegex(text.lower(), r"\b(certified|bank-safe|production-ready|guarantee)")


if __name__ == "__main__":
    unittest.main()
