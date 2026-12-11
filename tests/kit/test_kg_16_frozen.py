"""KG-16 F6c: a frozen preregistration never changes once committed, and LATEST only moves forward through a
registered amendment. Stdlib only: python3 -m unittest discover -s tests/kit

Checked on the real repo (vacuous until the first freeze) and, for the git-history rule, on a throwaway repo.
"""

import hashlib
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FROZEN = "experiments/prereg/frozen"
AMENDMENTS = "docs/experiment-amendments.md"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FILES = ["FREEZE.json", "SHA256SUMS", "preregistration.md"]


def frozen_problems(root: Path) -> list[str]:
    """Content rules for every frozen dir in the working tree."""
    base = root / FROZEN
    if not base.exists():
        return []
    out: list[str] = []
    dirs = sorted(p.name for p in base.iterdir() if p.is_dir())
    for name in dirs:
        d = base / name
        if not DATE_RE.match(name):
            out.append(f"{FROZEN}/{name}: not a YYYY-MM-DD dir")
            continue
        have = sorted(p.name for p in d.iterdir())
        if have != FILES:
            out.append(f"{FROZEN}/{name}: holds {have}, expected {FILES}")
            continue
        want = "".join(
            f"{hashlib.sha256((d / n).read_bytes()).hexdigest()}  {n}\n" for n in sorted(FILES) if n != "SHA256SUMS"
        )
        if (d / "SHA256SUMS").read_text(encoding="utf-8") != want:
            out.append(f"{FROZEN}/{name}: SHA256SUMS does not match the files")
        doc = json.loads((d / "FREEZE.json").read_text(encoding="utf-8"))
        if doc.get("date") != name:
            out.append(f"{FROZEN}/{name}: FREEZE.json date {doc.get('date')!r} ≠ dir name")
        parent = doc.get("parent")
        if parent is not None:
            if parent.get("date") not in dirs or parent["date"] >= name:
                out.append(f"{FROZEN}/{name}: parent {parent.get('date')!r} is not an earlier frozen dir")
            amend = doc.get("amendment") or ""
            text = (root / AMENDMENTS).read_text(encoding="utf-8") if (root / AMENDMENTS).is_file() else ""
            if not amend or f"## {amend} " not in text:
                out.append(f"{FROZEN}/{name}: amendment {amend!r} has no entry in {AMENDMENTS}")
        elif doc.get("amendment") is not None:
            out.append(f"{FROZEN}/{name}: an amendment freeze must name its parent")
    latest = base / "LATEST"
    if dirs and (not latest.is_file() or latest.read_text(encoding="utf-8").strip() != dirs[-1]):
        out.append(f"{FROZEN}/LATEST must name the newest frozen dir ({dirs[-1]})")
    return out


def history_problems(root: Path) -> list[str]:
    """No commit ever modified, deleted or renamed a file inside a frozen dir (LATEST may move)."""
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--diff-filter=MDR", "--name-only", "--format=", "--", FROZEN],
        capture_output=True, text=True, check=False,
    )
    if out.returncode != 0:
        return [f"git log failed: {out.stderr.strip()}"]
    touched = {p for p in out.stdout.split() if p and not p.endswith("/LATEST")}
    return [f"{p}: changed after it was frozen" for p in sorted(touched)]


class RealRepo(unittest.TestCase):
    def test_KG_16_frozen_dirs_are_intact(self):
        self.assertEqual(frozen_problems(ROOT), [])

    def test_KG_16_no_frozen_file_was_ever_edited(self):
        self.assertEqual(history_problems(ROOT), [])


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.tmp), "-c", "user.email=t@t", "-c", "user.name=t", *args], check=True, capture_output=True)

    def freeze(self, name, parent=None, amendment=None):
        d = self.tmp / FROZEN / name
        d.mkdir(parents=True)
        (d / "preregistration.md").write_text("# prereg\n", encoding="utf-8")
        (d / "FREEZE.json").write_text(json.dumps({"date": name, "parent": parent, "amendment": amendment}), encoding="utf-8")
        (d / "SHA256SUMS").write_text(
            "".join(f"{hashlib.sha256((d / n).read_bytes()).hexdigest()}  {n}\n" for n in ("FREEZE.json", "preregistration.md")),
            encoding="utf-8",
        )
        (self.tmp / FROZEN / "LATEST").write_text(name + "\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", f"freeze {name}")
        return d

    def test_KG_16_valid_chain_passes(self):
        self.freeze("2026-12-15")
        (self.tmp / "docs").mkdir()
        (self.tmp / AMENDMENTS).write_text("## AMENDMENT-2 · x\n", encoding="utf-8")
        self.freeze("2026-12-20", parent={"date": "2026-12-15"}, amendment="AMENDMENT-2")
        self.assertEqual(frozen_problems(self.tmp), [])
        self.assertEqual(history_problems(self.tmp), [])

    def test_KG_16_edited_frozen_file_fails_content_and_history(self):
        d = self.freeze("2026-12-15")
        (d / "preregistration.md").write_text("# edited\n", encoding="utf-8")
        self.assertTrue(any("SHA256SUMS" in p for p in frozen_problems(self.tmp)))
        self.git("commit", "-qam", "edit")
        self.assertTrue(history_problems(self.tmp))

    def test_KG_16_unregistered_amendment_and_stale_latest_fail(self):
        self.freeze("2026-12-15")
        self.freeze("2026-12-20", parent={"date": "2026-12-15"}, amendment="AMENDMENT-7")
        (self.tmp / FROZEN / "LATEST").write_text("2026-12-15\n", encoding="utf-8")
        probs = frozen_problems(self.tmp)
        self.assertTrue(any("AMENDMENT-7" in p for p in probs))
        self.assertTrue(any("LATEST" in p for p in probs))

    def test_KG_16_deleting_a_frozen_dir_fails_history(self):
        d = self.freeze("2026-12-15")
        for f in d.iterdir():
            f.unlink()
        self.git("add", "-A")
        self.git("commit", "-qm", "delete")
        self.assertTrue(history_problems(self.tmp))


if __name__ == "__main__":
    unittest.main()
