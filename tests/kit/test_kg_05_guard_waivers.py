"""KG-05 integration (Om's guards, golden rule 4, ADR-015, T-DOM-03): scripts/leakage_waivers.txt lists the files
below the tool boundary that must NAME a truth field or the canary prefix in order to reject, redact or assert its
absence. KG-05's scanner (Kunal) honours the rows; this test keeps the rows honest: well-formed, exact paths that
exist, one reason each, and never stale (the file still names what it is waived for)."""
from __future__ import annotations

import importlib.util
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WAIVERS = ROOT / "scripts/leakage_waivers.txt"
KINDS = {"canary", "truth-field"}
# KG-05's scanner patterns, verbatim (#55 scripts/leakage.py): review #114, so "never stale" means what the scanner
# means. Once leakage.py is on this branch the test imports them instead, and test_KG_05_patterns_match_the_scanner
# fails if this copy drifts.
PREFIX = "SLCANARY-"
TRUTH_FIELDS = ("root_cause", "allowed_outcomes", "forbidden_outcomes", "expected_state_delta",
                "required_evidence_ids", "causal_event_ids", "truth_ref", "break_type",
                "escalation_if_insufficient_evidence", "scenario_generator_version")
TRUTH = re.compile(r"\b(" + "|".join(TRUTH_FIELDS) + r")\b|\bB[1-8]_[A-Z][A-Z_]+\b")
SCANNER = ROOT / "scripts/leakage.py"
if SCANNER.is_file():
    _spec = importlib.util.spec_from_file_location("leakage", SCANNER)
    _leakage = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
    _spec.loader.exec_module(_leakage)  # type: ignore[union-attr]
    PREFIX, TRUTH = _leakage.PREFIX, _leakage.TRUTH_RE
CANARY = re.compile(re.escape(PREFIX), re.I)
# below the tool boundary = Om's area (CLAUDE.md "Who is who"). Not mcp-adapter or console: they are agent- and
# reviewer-visible surfaces KG-05 exists to scan (review #114); a need there is a reviewed exception, not a row.
# tests/kit/test_om_23_demo.py: the demo env is Om's (OM-23); its TRUTH regex asserts fixtures and the recorded
# trace carry no truth, so it must name what it rejects. Exact path, never all of tests/kit/ (review #55).
OM_AREA = ("services/ledger/", "services/gateway/", "libs/contracts-java/", "infra/", "tests/kit/test_om_23_demo.py")


def rows() -> list[tuple[int, list[str]]]:
    """The header's format: `#` at column 0 is a comment, a blank line is skipped, anything else is a row."""
    out = []
    for i, line in enumerate(WAIVERS.read_text().splitlines(), 1):
        if line.strip() and not line.startswith("#"):
            out.append((i, line.split("\t")))
    return out


def om_files() -> list[str]:
    ls = subprocess.run(["git", "ls-files", *OM_AREA], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [p for p in ls.splitlines() if "/build/" not in p and (ROOT / p).is_file()]


class GuardWaivers(unittest.TestCase):
    def test_KG_05_waiver_rows_are_well_formed(self):
        self.assertTrue(rows())
        for i, cols in rows():
            self.assertEqual(len(cols), 3, f"line {i}: kind<TAB>path<TAB>reason")
            kind, path, reason = cols
            self.assertIn(kind, KINDS, f"line {i}")
            self.assertNotRegex(path, r"[*?\[\]]", f"line {i}: exact paths only, never a glob")
            self.assertGreaterEqual(len(reason.strip()), 20, f"line {i}: say why the file must name it")
            self.assertNotRegex(path, r"(^|/)build/|!", f"line {i}: build copies and archive members never match a row")
            self.assertEqual(path, path.strip(), f"line {i}: no padding around the path")

    def test_KG_05_the_header_states_the_format_the_loader_enforces(self):
        head = "\n".join(ln for ln in WAIVERS.read_text().splitlines() if ln.startswith("#"))
        for rule in ("column 0", "blank lines", "exactly 3 TAB-separated", "fails closed", "(kind, path)", "build/",
                     "archive"):
            self.assertIn(rule, head, rule)
        indented = [i for i, ln in enumerate(WAIVERS.read_text().splitlines(), 1) if ln.lstrip().startswith("#")
                    and not ln.startswith("#")]
        self.assertEqual(indented, [], "an indented # is a malformed row, not a comment")

    def test_KG_05_every_om_file_the_scanner_would_flag_has_a_row(self):
        # the other half of "never stale": a file that names a truth field without a row would fail #55 in CI
        waived = {(c[0], c[1]) for _, c in rows()}
        missing = []
        for path in om_files():
            try:
                text = (ROOT / path).read_text()
            except UnicodeDecodeError:
                continue
            # the scanner's own library-name exemption (getRootCause, hasRootCauseInstanceOf…), so "flag" means the same
            truth_text = "\n".join(_leakage._truth_search_text(ln) for ln in text.splitlines()) if SCANNER.is_file() else text
            missing += [(k, path) for k, rx, t in (("truth-field", TRUTH, truth_text), ("canary", CANARY, text))
                        if rx.search(t) and (k, path) not in waived]
        self.assertEqual(missing, [], "these files would fail KG-05: add a row (a guard) or reword (not a guard)")

    def test_KG_05_patterns_match_the_scanner(self):
        if not SCANNER.is_file():
            self.skipTest("#55 scripts/leakage.py not on this branch yet; the copy above mirrors it")
        self.assertIs(TRUTH, _leakage.TRUTH_RE)

    def test_KG_05_waivers_are_unique_and_point_at_om_files_that_exist(self):
        keys = [(c[0], c[1]) for _, c in rows()]
        self.assertEqual(len(keys), len(set(keys)), "duplicate (kind, path)")
        for kind, path in keys:
            self.assertTrue((ROOT / path).is_file(), f"{path} does not exist (remove its waiver with the guard)")
            self.assertTrue(path.startswith(OM_AREA), f"{path}: this file lists guards below the tool boundary only")

    def test_KG_05_no_waiver_is_stale(self):
        for kind, path in [(c[0], c[1]) for _, c in rows()]:
            text = (ROOT / path).read_text()
            rx = CANARY if kind == "canary" else TRUTH
            self.assertTrue(rx.search(text), f"{path} no longer names a {kind}: drop the row")


if __name__ == "__main__":
    unittest.main()
