"""OM-26 follow-up: generated board docs are built, not committed. TRACEABILITY.md and the effort summary changed on
every board edit, so each merge to main conflicted or went stale on every open PR, and each fix-up push dismissed
approvals. They are now gitignored outputs of `make trace`; CI builds them (the boards must parse) and `board-check`
stays the coverage gate. Stdlib only: python3 -m unittest discover -s tests/kit"""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GENERATED = ("docs/team/TRACEABILITY.md", "docs/team/SUMMARY.md")


class NotCommitted(unittest.TestCase):
    def test_OM_26_generated_docs_are_gitignored(self):
        for rel in GENERATED:
            r = subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT, check=False)
            self.assertEqual(r.returncode, 0, f"{rel} must be gitignored")

    def test_OM_26_generated_docs_are_not_tracked(self):
        out = subprocess.run(["git", "ls-files", *GENERATED], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "")

    def test_OM_26_ci_no_longer_diffs_generated_docs(self):
        wf = (ROOT / ".github/workflows/kit-checks.yml").read_text(encoding="utf-8")
        self.assertNotRegex(wf, r"git diff --exit-code[^\n]*(TRACEABILITY|PLAN)\.md")
        self.assertIn("board.py trace", wf, "CI must still build the matrix (boards must parse)")

    def test_OM_26_trace_check_does_not_compare_committed_copies(self):
        mk = (ROOT / "Makefile").read_text(encoding="utf-8")
        block = re.search(r"^trace-check:.*?(?=^\S)", mk, re.S | re.M)
        assert block is not None, "Makefile has no trace-check target"
        self.assertNotIn("cmp ", block.group(0))


class SummaryWrite(unittest.TestCase):
    """board.py summary --write goes to SUMMARY.md, never into PLAN.md (whose old table is frozen)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / "scripts", self.tmp / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "docs/team", self.tmp / "docs/team")
        # board.py also reads the spec index for required IDs
        shutil.copytree(ROOT / "docs/spec", self.tmp / "docs/spec")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_OM_26_summary_write_targets_summary_md_and_leaves_plan_alone(self):
        plan = self.tmp / "docs/team/PLAN.md"
        before = plan.read_bytes()
        r = subprocess.run([sys.executable, "scripts/board.py", "summary", "--write"], cwd=self.tmp,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(plan.read_bytes(), before)
        text = (self.tmp / "docs/team/SUMMARY.md").read_text(encoding="utf-8")
        self.assertIn("| person |", text)
        self.assertIn("GENERATED", text)


if __name__ == "__main__":
    unittest.main()
