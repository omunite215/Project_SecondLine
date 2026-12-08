"""KG-05 integration (Om's guards, golden rule 4, ADR-015, T-DOM-03): scripts/leakage_waivers.txt lists the files
below the tool boundary that must NAME a truth field or the canary prefix in order to reject, redact or assert its
absence. KG-05's scanner (Kunal) honours the rows; this test keeps the rows honest: well-formed, exact paths that
exist, one reason each, and never stale (the file still names what it is waived for)."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WAIVERS = ROOT / "scripts/leakage_waivers.txt"
KINDS = {"canary", "truth-field"}
CANARY = re.compile(r"slcanary-", re.I)
# the scanner's truth vocabulary (contracts_check.TRUTH_NAMES) plus the B1-B8 root-cause labels
TRUTH = re.compile(r"(?i)(truth|root[_-]?cause|allowed_outcomes|forbidden_outcomes|expected_state_delta|"
                   r"required_evidence_ids|oracle|canary|break_(type|kind)|injected|hidden)|\bB[1-8](_[A-Z_]+)?\b")
# below the tool boundary = Om's area (CLAUDE.md "Who is who"); Kunal's privileged packages have their own rule
OM_AREA = ("services/ledger/", "services/gateway/", "services/mcp-adapter/", "libs/contracts-java/", "infra/",
           "apps/console/")


def rows() -> list[tuple[int, list[str]]]:
    out = []
    for i, line in enumerate(WAIVERS.read_text().splitlines(), 1):
        if line.strip() and not line.startswith("#"):
            out.append((i, line.split("\t")))
    return out


class GuardWaivers(unittest.TestCase):
    def test_KG_05_waiver_rows_are_well_formed(self):
        self.assertTrue(rows())
        for i, cols in rows():
            self.assertEqual(len(cols), 3, f"line {i}: kind<TAB>path<TAB>reason")
            kind, path, reason = cols
            self.assertIn(kind, KINDS, f"line {i}")
            self.assertNotRegex(path, r"[*?\[\]]", f"line {i}: exact paths only, never a glob")
            self.assertGreaterEqual(len(reason.strip()), 20, f"line {i}: say why the file must name it")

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
