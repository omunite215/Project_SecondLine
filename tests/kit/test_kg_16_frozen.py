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


def _section(text: str, heading: str):
    """The markdown section whose heading line contains `heading` (same rule as sl_eval.prereg.core._section)."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+)\s", line)
        if m and heading in line:
            level = len(m.group(1))
            body = [line]
            for nxt in lines[i + 1 :]:
                n = re.match(r"^(#+)\s", nxt)
                if n and len(n.group(1)) <= level:
                    break
                body.append(nxt)
            return "\n".join(body)
    return None


def amendment_problem(root: Path, amendment: str):
    """Same rule as sl_eval.prereg.core._amendment_ok (pinned by test_KG_16_kit_amendment_rule_matches_core):
    a registered entry, signed by both, Type: AMENDMENT. None = OK."""
    path = root / AMENDMENTS
    section = _section(path.read_text(encoding="utf-8"), f"{amendment} ") if path.is_file() else None
    if section is None:
        return f"{amendment} has no entry in {AMENDMENTS} (/amend first)"
    low = section.lower()
    if not ("om ☑" in low and "kunal ☑" in low):
        return f"{amendment} in {AMENDMENTS} lacks om ☑ and kunal ☑"
    if "Type: AMENDMENT" not in section:
        return f"{amendment} is not Type: AMENDMENT; only an AMENDMENT changes a frozen design (F8)"
    return None


def frozen_problems(root: Path) -> list[str]:
    """Content rules for every frozen dir in the working tree. The dirs form one chain: only the oldest is a first
    freeze; every later one names the immediately previous dir (date + freeze_sha256) and a registered, signed,
    single-use AMENDMENT (Om #137 must-fix 2)."""
    base = root / FROZEN
    if not base.exists():
        return []
    out: list[str] = []
    dirs = sorted(p.name for p in base.iterdir() if p.is_dir())
    valid: list[str] = []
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
        valid.append(name)
    used: dict[str, str] = {}
    for i, name in enumerate(valid):
        doc = json.loads((base / name / "FREEZE.json").read_text(encoding="utf-8"))
        if doc.get("date") != name:
            out.append(f"{FROZEN}/{name}: FREEZE.json date {doc.get('date')!r} ≠ dir name")
        parent, amend = doc.get("parent"), doc.get("amendment")
        if i == 0:
            if parent is not None or amend is not None:
                out.append(f"{FROZEN}/{name}: the oldest freeze must have parent null and amendment null")
            continue
        prev = valid[i - 1]
        if parent is None:
            out.append(f"{FROZEN}/{name}: only the oldest freeze may have a null parent (a second first freeze)")
        else:
            prev_sha = "sha256:" + hashlib.sha256((base / prev / "FREEZE.json").read_bytes()).hexdigest()
            if parent.get("date") != prev:
                out.append(f"{FROZEN}/{name}: parent {parent.get('date')!r} is not the previous frozen dir {prev!r}")
            if parent.get("freeze_sha256") != prev_sha:
                out.append(f"{FROZEN}/{name}: parent freeze_sha256 does not match {prev}/FREEZE.json")
        if not amend:
            out.append(f"{FROZEN}/{name}: a later freeze must name its AMENDMENT")
            continue
        if amend in used:
            out.append(f"{FROZEN}/{name}: amendment {amend!r} was already used by {used[amend]}")
        used.setdefault(amend, name)
        bad = amendment_problem(root, amend)
        if bad:
            out.append(f"{FROZEN}/{name}: {bad}")
    latest = base / "LATEST"
    if valid and (not latest.is_file() or latest.read_text(encoding="utf-8").strip() != valid[-1]):
        out.append(f"{FROZEN}/LATEST must name the newest frozen dir ({valid[-1]})")
    return out


def history_problems(root: Path) -> list[str]:
    """No commit ever modified, deleted or renamed a file inside a frozen dir (LATEST may move). Refuses a shallow
    clone, where `git log` sees one commit and the check would pass vacuously (Om #137 must-fix 1)."""
    shallow = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--is-shallow-repository"], capture_output=True, text=True, check=False
    )
    if shallow.returncode != 0:
        return [f"git rev-parse failed: {shallow.stderr.strip()}"]
    if shallow.stdout.strip() == "true":
        return ["shallow clone: the frozen-history check needs full history (actions/checkout fetch-depth: 0)"]
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--diff-filter=MDR", "--name-only", "--format=", "--", FROZEN],
        capture_output=True, text=True, check=False,
    )
    if out.returncode != 0:
        return [f"git log failed: {out.stderr.strip()}"]
    touched = {p for p in out.stdout.split() if p and not p.endswith("/LATEST")}
    return [f"{p}: changed after it was frozen" for p in sorted(touched)]


SIGNED = "- Type: AMENDMENT\n- Approved by: om ☑ kunal ☑\n"


class RealRepo(unittest.TestCase):
    def test_KG_16_frozen_dirs_are_intact(self):
        self.assertEqual(frozen_problems(ROOT), [])

    def test_KG_16_no_frozen_file_was_ever_edited(self):
        self.assertEqual(history_problems(ROOT), [])

    def test_KG_16_ci_kit_job_checks_out_full_history(self):
        wf = (ROOT / ".github/workflows/kit-checks.yml").read_text(encoding="utf-8")
        self.assertRegex(wf, r"actions/checkout@[^\n]*\n\s+with:\n\s+fetch-depth: 0\b")


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.tmp), "-c", "user.email=t@t", "-c", "user.name=t", *args], check=True, capture_output=True)

    def sha(self, name):
        return "sha256:" + hashlib.sha256((self.tmp / FROZEN / name / "FREEZE.json").read_bytes()).hexdigest()

    def amendments(self, text):
        (self.tmp / "docs").mkdir(exist_ok=True)
        (self.tmp / AMENDMENTS).write_text(text, encoding="utf-8")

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
        self.amendments("## AMENDMENT-2 · x\n" + SIGNED + "\n## AMENDMENT-3 · y\n" + SIGNED)
        self.freeze("2026-12-20", parent={"date": "2026-12-15", "freeze_sha256": self.sha("2026-12-15")}, amendment="AMENDMENT-2")
        self.freeze("2026-12-28", parent={"date": "2026-12-20", "freeze_sha256": self.sha("2026-12-20")}, amendment="AMENDMENT-3")
        self.assertEqual(frozen_problems(self.tmp), [])
        self.assertEqual(history_problems(self.tmp), [])

    def test_KG_16_second_first_freeze_fails(self):
        self.freeze("2026-12-15")
        self.freeze("2026-12-20")  # hand-made: parent null, amendment null, LATEST moved
        self.assertTrue(any("null parent" in p for p in frozen_problems(self.tmp)))

    def test_KG_16_parent_must_be_the_previous_dir_with_its_hash(self):
        self.freeze("2026-12-15")
        self.amendments("## AMENDMENT-2 · x\n" + SIGNED + "\n## AMENDMENT-3 · y\n" + SIGNED)
        self.freeze("2026-12-20", parent={"date": "2026-12-15", "freeze_sha256": self.sha("2026-12-15")}, amendment="AMENDMENT-2")
        self.freeze("2026-12-28", parent={"date": "2026-12-15", "freeze_sha256": self.sha("2026-12-15")}, amendment="AMENDMENT-3")
        self.assertTrue(any("not the previous frozen dir" in p for p in frozen_problems(self.tmp)))

    def test_KG_16_parent_hash_must_match(self):
        self.freeze("2026-12-15")
        self.amendments("## AMENDMENT-2 · x\n" + SIGNED)
        self.freeze("2026-12-20", parent={"date": "2026-12-15", "freeze_sha256": "sha256:" + "0" * 64}, amendment="AMENDMENT-2")
        self.assertTrue(any("freeze_sha256 does not match" in p for p in frozen_problems(self.tmp)))

    def test_KG_16_heading_alone_is_not_an_amendment(self):
        self.freeze("2026-12-15")
        self.amendments("## AMENDMENT-2 · x\n- Type: AMENDMENT\n- om ☑ kunal ☐\n\n## EXPLORATORY-1 · e\n- Type: EXPLORATORY\n- om ☑ kunal ☑\n")
        self.freeze("2026-12-20", parent={"date": "2026-12-15", "freeze_sha256": self.sha("2026-12-15")}, amendment="AMENDMENT-2")
        self.assertTrue(any("lacks om ☑ and kunal ☑" in p for p in frozen_problems(self.tmp)))
        self.freeze("2026-12-28", parent={"date": "2026-12-20", "freeze_sha256": self.sha("2026-12-20")}, amendment="EXPLORATORY-1")
        self.assertTrue(any("not Type: AMENDMENT" in p for p in frozen_problems(self.tmp)))

    def test_KG_16_reused_amendment_id_fails(self):
        self.freeze("2026-12-15")
        self.amendments("## AMENDMENT-2 · x\n" + SIGNED)
        self.freeze("2026-12-20", parent={"date": "2026-12-15", "freeze_sha256": self.sha("2026-12-15")}, amendment="AMENDMENT-2")
        self.freeze("2026-12-28", parent={"date": "2026-12-20", "freeze_sha256": self.sha("2026-12-20")}, amendment="AMENDMENT-2")
        self.assertTrue(any("already used" in p for p in frozen_problems(self.tmp)))

    def test_KG_16_shallow_clone_fails_history(self):
        self.freeze("2026-12-15")
        (self.tmp / "x.txt").write_text("x\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "second")
        clone = Path(tempfile.mkdtemp()) / "c"
        subprocess.run(["git", "clone", "-q", "--depth", "1", self.tmp.as_uri(), str(clone)], check=True, capture_output=True)
        self.assertTrue(any("shallow clone" in p for p in history_problems(clone)))

    def test_KG_16_edited_frozen_file_fails_content_and_history(self):
        d = self.freeze("2026-12-15")
        (d / "preregistration.md").write_text("# edited\n", encoding="utf-8")
        self.assertTrue(any("SHA256SUMS" in p for p in frozen_problems(self.tmp)))
        self.git("commit", "-qam", "edit")
        self.assertTrue(history_problems(self.tmp))

    def test_KG_16_unregistered_amendment_and_stale_latest_fail(self):
        self.freeze("2026-12-15")
        self.freeze("2026-12-20", parent={"date": "2026-12-15", "freeze_sha256": self.sha("2026-12-15")}, amendment="AMENDMENT-7")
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
