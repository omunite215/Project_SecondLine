"""OM-21 (§17, T-UI-01): CI runs the console checks whenever the console or the contracts it is generated from change."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import ci_changes  # noqa: E402

WORKFLOW = (ROOT / ".github/workflows/ci.yml").read_text()
MAKE = (ROOT / "Makefile").read_text()


class ConsoleCi(unittest.TestCase):
    def test_OM_21_console_paths_run_the_console_job(self):
        for p in ("apps/console/app/page.tsx", "packages/contracts/openapi/review.yaml",
                  "infra/review/users.json", "packages/contracts/test-vectors/action_digest.json"):
            self.assertTrue(ci_changes.classify([p])["console"], p)

    def test_OM_21_ledger_only_change_skips_the_console_job(self):
        self.assertFalse(ci_changes.classify(["services/ledger/build.gradle.kts"])["console"])

    def test_OM_21_workflow_has_a_gated_console_job_running_make_test_console(self):
        job = re.search(r"^  console:.*\n((?:    .*\n|\n)+)", WORKFLOW, re.M)
        assert job is not None, "ci.yml defines a console job"
        self.assertIn("needs.changes.outputs.console == 'true'", job.group(1))
        self.assertIn("make test-console", job.group(1))
        self.assertIn("git diff --exit-code", job.group(1))  # generated API types match the contract
        self.assertIn("console: ${{ steps.c.outputs.console }}", WORKFLOW)

    def test_OM_21_make_test_console_is_built(self):
        body = re.search(r"^test-console:.*\n((?:\t.*\n)+)", MAKE, re.M)
        assert body is not None
        self.assertNotIn("todo,OM-21", body.group(1))
        for step in ("typecheck", "test:unit", "test:e2e"):
            self.assertIn(step, body.group(1))


if __name__ == "__main__":
    unittest.main()
