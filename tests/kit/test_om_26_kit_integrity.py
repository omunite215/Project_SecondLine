"""OM-26 kit integrity (§19 §21): board checks, CI parity.
Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))


class BoardInTempCopy(unittest.TestCase):
    """board.py run against a throwaway copy of scripts/ + docs/team/, never the real boards."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / "scripts", self.tmp / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "docs/team", self.tmp / "docs/team")
        self.team = self.tmp / "docs/team"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def board(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(self.tmp / "scripts/board.py"), *args],
                              capture_output=True, text=True, cwd=self.tmp)

    def test_OM_26_board_copy_is_valid(self):
        self.assertEqual(self.board("check").returncode, 0)

    def test_OM_26_cut_cards_do_not_cover_spec_ids(self):
        for f in ("OM.md", "KUNAL.md", "SHARED.md"):
            p = self.team / f
            p.write_text(re.sub(r"status:\s*\w+", "status: cut", p.read_text()))
        r = self.board("check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("uncovered", r.stdout)

    def _owners(self, cid: str) -> str:
        code = f"import board; c = board.load()[0]['{cid}']; print(c.owners, c.est)"
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                              cwd=self.tmp / "scripts").stdout.strip()

    def test_KG_21_owner_token_reassigns_a_card_without_renumbering_it(self):
        p = self.team / "KUNAL.md"
        text, n = re.subn(r"(### KG-21 .*\n- meta: [^\n]*?)( \| status:)", r"\1 | owner: om\2", p.read_text())
        self.assertEqual(n, 1, "fixture: KG-21 meta line not found")
        p.write_text(text)
        self.assertEqual(self.board("check").returncode, 0, self.board("check").stdout)
        self.assertEqual(self._owners("KG-21"), "['om'] {'om': 1.5}")
        self.assertEqual(self._owners("KG-20"), "['kg'] {'kg': 3.0}")

    def test_KG_21_owner_token_rejects_unknown_owner(self):
        p = self.team / "KUNAL.md"
        p.write_text(re.sub(r"(### KG-21 .*\n- meta: [^\n]*?)( \| status:)", r"\1 | owner: bob\2", p.read_text()))
        self.assertNotEqual(self.board("check").returncode, 0)

    def test_OM_26_set_fails_when_meta_has_no_status(self):
        p = self.team / "OM.md"
        text, n = re.subn(r"(### OM-26 .*\n- meta: [^\n]*?) \| status: \w+", r"\1", p.read_text())
        self.assertEqual(n, 1, "fixture: OM-26 meta line not found")
        p.write_text(text)
        r = self.board("set", "OM-26", "review", "--evidence", "x")
        self.assertNotEqual(r.returncode, 0, r.stdout)


class CiParity(unittest.TestCase):
    def test_OM_26_kit_check_includes_generated_docs_check(self):
        mk = (ROOT / "Makefile").read_text()
        m = re.search(r"^kit-check:([^#\n]*)", mk, re.M)
        assert m
        deps = m.group(1).split()
        self.assertIn("trace-check", deps)
        self.assertRegex(mk, r"(?m)^trace-check:")

if __name__ == "__main__":
    unittest.main()
