"""OM-24 §11 REQ-015 T-DOC-01: the threat model has one row per SEC-01..14; every row cites tests that exist in this
repository's sources (Java, Python or Rego) or names a gap with its owning card; the docs follow the claims rule."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODEL = (ROOT / "docs/security-threat-model.md").read_text()
DOCS = {p: (ROOT / p).read_text() for p in ("ARCHITECTURE.md", "docs/security-threat-model.md", "docs/runbooks.md")}
SOURCES = [p for g in ("services/*/src/test/**/*.java", "tests/**/*.py", "infra/opa/**/*_test.rego", "packages/**/tests/**/*.py")
           for p in ROOT.glob(g) if "/build/" not in p.as_posix()]
CORPUS = "\n".join(p.read_text(errors="ignore") for p in SOURCES)
FORBIDDEN = r"\b(certified|bank-safe|regulator-approved|prevents all fraud|production-ready)\b"


def rows() -> dict[str, list[str]]:
    out = {}
    for line in MODEL.splitlines():
        m = re.match(r"\|\s*(SEC-\d\d)\s*\|", line)
        if m:
            out[m.group(1)] = [c.strip() for c in line.strip().strip("|").split("|")]
    return out


class ThreatModel(unittest.TestCase):
    def test_OM_24_one_row_per_sec_threat(self):
        self.assertEqual(sorted(rows()), [f"SEC-{i:02d}" for i in range(1, 15)])

    def test_OM_24_every_cited_test_exists(self):
        for sec, cells in rows().items():
            tests = re.findall(r"`([A-Za-z_][A-Za-z0-9_]+)`", cells[3])
            self.assertTrue(tests, f"{sec}: cites no test")
            for t in tests:
                # Java `void t(`, Python `def t(`, Rego `t if {` at the start of a line
                found = re.search(rf"(?:void|def) {re.escape(t)}\(|^{re.escape(t)} if\b", CORPUS, re.M)
                self.assertIsNotNone(found, f"{sec}: {t} not found in test sources")

    def test_OM_24_every_row_has_a_result_and_a_gap_names_its_card(self):
        for sec, cells in rows().items():
            self.assertRegex(cells[4], r"^pass\b", sec)
            gap = cells[5]
            if gap.lower() != "none":
                self.assertRegex(gap, r"\b(KG|OM|SH)-\d+\b|PLANNED|ADR-\d+", f"{sec}: a gap names its owning card")

    def test_OM_24_docs_follow_the_claims_rule(self):
        for path, text in DOCS.items():
            self.assertNotRegex(text.lower(), FORBIDDEN, path)


if __name__ == "__main__":
    unittest.main()
