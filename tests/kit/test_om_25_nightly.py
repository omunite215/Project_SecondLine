"""OM-25 nightly stack job (KG-14 O1, answered on #139): the stack-bound suites too slow for PR CI run on a schedule.
It must never become a PR check (a required check it can't report would block every merge), read-only token, and
always tear the stack down. Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""
import re
import unittest
from pathlib import Path

from test_om_25_ci_guards import always_on_pr_contexts, top_block, triggers

ROOT = Path(__file__).resolve().parents[2]
NIGHTLY = ROOT / ".github/workflows/nightly.yml"


class Nightly(unittest.TestCase):
    def setUp(self):
        self.assertTrue(NIGHTLY.exists(), "OM-25: .github/workflows/nightly.yml is missing")
        self.text = NIGHTLY.read_text()

    def test_OM_25_nightly_runs_only_on_schedule_or_by_hand(self):
        self.assertEqual(triggers(self.text), {"schedule", "workflow_dispatch"})
        self.assertEqual(always_on_pr_contexts(self.text), set(), "nightly must never report on a PR")

    def test_OM_25_nightly_has_a_valid_cron(self):
        crons = re.findall(r"cron:\s*['\"]([^'\"]+)['\"]", self.text)
        self.assertEqual(len(crons), 1)
        self.assertEqual(len(crons[0].split()), 5, crons[0])

    def test_OM_25_nightly_token_is_read_only(self):
        self.assertEqual([l.strip() for l in top_block(self.text, "permissions")[1:] if l.strip()], ["contents: read"])

    def test_OM_25_nightly_runs_redteam_and_leakage_on_the_stack(self):
        self.assertIn('make up PROFILES="core app"', self.text)
        self.assertIn("make test-redteam", self.text)
        self.assertIn("make leakage-check", self.text)

    def test_OM_25_nightly_always_tears_down_and_is_bounded(self):
        self.assertRegex(self.text, r"- if: always\(\)\s*\n\s*run: make down")
        self.assertRegex(self.text, r"timeout-minutes:\s*\d+")


if __name__ == "__main__":
    unittest.main()
