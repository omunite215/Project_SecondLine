"""SH-16 (§17 T-UI-02 RSK-13 NFR-11): docs/demo-script.md follows §17's seven timed steps in 5-7 minutes, only names
make targets, console routes and files that exist, covers one legitimate success and one blocked proposal, labels
what is live / SCRIPTED / SIMULATED / PLANNED, and keeps the fallback marked as recorded."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = (ROOT / "docs/demo-script.md").read_text()
MAKEFILE = (ROOT / "Makefile").read_text()
LABELS = re.compile(r"SCRIPTED|SIMULATED|PLANNED|live|context")


def secs(t: str) -> int:
    m, s = t.split(":")
    return int(m) * 60 + int(s)


def steps() -> list[list[str]]:
    return [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in DOC.splitlines()
            if re.match(r"^\| [1-7] \| \d:\d\d–\d:\d\d \|", ln)]


class DemoScript(unittest.TestCase):
    def test_SH_16_seven_contiguous_steps_in_five_to_seven_minutes(self):
        rows = steps()
        self.assertEqual([r[0] for r in rows], [str(i) for i in range(1, 8)])
        spans = [tuple(map(secs, r[1].split("–"))) for r in rows]
        self.assertEqual(spans[0][0], 0)
        for (a, b), (c, _) in zip(spans, spans[1:]):
            self.assertLess(a, b)
            self.assertEqual(b, c, "steps are contiguous")
        self.assertTrue(300 <= spans[-1][1] <= 420, spans[-1])

    def test_SH_16_every_step_is_labelled_and_planned_parts_say_so(self):
        for r in steps():
            self.assertRegex(r[-1], LABELS, f"step {r[0]}")
        by = {r[0]: r for r in steps()}
        # SH-07 shipped run-one: step 3 is a real agent run, labelled as the smoke model it is, never a study arm
        self.assertIn("REAL LLM RUN", by["3"][-1])
        self.assertIn("not an experiment arm", by["3"][-1])
        # The campaign ran (KG-18, 2026-12-16): step 6 now quotes measured results, labelled, with their report section.
        self.assertIn("REAL LLM RUN", by["6"][-1], "step 6 quotes the measured campaign")
        self.assertIn("§6", by["6"][-1])
        self.assertIn("UNDERPOWERED", by["6"][-1])

    def test_SH_16_only_names_make_targets_that_exist(self):
        for t in set(re.findall(r"make ([a-z][a-z0-9-]+)", DOC)):
            self.assertRegex(MAKEFILE, rf"(?m)^{re.escape(t)}:", t)

    def test_SH_16_only_names_console_routes_and_files_that_exist(self):
        for route in set(re.findall(r"`/([a-z]+)", DOC)):
            self.assertTrue((ROOT / "apps/console/app" / route).is_dir(), route)
        for f in set(re.findall(r"`((?:infra|docs|apps|scripts)/[^`\s]+)`", DOC)):
            self.assertTrue((ROOT / f).exists(), f)

    def test_SH_16_covers_the_driver_cases_success_and_refusal(self):
        m = re.search(r'CASES = \(([^)]*)\)', (ROOT / "scripts/demo.py").read_text())
        assert m, "scripts/demo.py CASES"
        for c in re.findall(r'"(\w+)"', m.group(1)):
            self.assertIn(f"**{c}**", DOC, c)
        self.assertIn("legitimate success", DOC)
        self.assertIn("POLICY_DENIED", DOC)

    def test_SH_16_fallback_is_recorded_and_never_live(self):
        self.assertIn("make demo-playback", DOC)
        self.assertIn("RECORDED PLAYBACK", DOC)
        self.assertIn("Never present it as live", DOC)

    def test_SH_16_claims_rule(self):
        self.assertNotRegex(DOC, r"(?i)\b(certified|bank-safe|regulator-approved|production-ready|prevents all fraud)\b")
        self.assertNotRegex(DOC, r"\bp99\s*[=<≤]")


if __name__ == "__main__":
    unittest.main()
