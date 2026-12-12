"""SH-12 (§3 §11, REQ-015, NFR-05): docs/risk-control-matrix.md covers F1-F10 and SEC-01-14; every row links a test
that exists, or states its gap; the claims rule holds (mapping != compliance, no banned claims)."""
from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs/risk-control-matrix.md"
# evidence that lives on another open PR's branch (the stack forks at OM-20): it must name that PR in its row
ELSEWHERE = {
    "OM_18_BrokerOutageChaosTest": "#103", "docs/chaos-results.md": "#103",
    "test_om_06_forward.py": "#80", "test_om_06_tools.py": "#80",
    "OM-28/OM-29 tests": "#84",
}
BANNED = re.compile(r"\b(bank-safe|regulator-approved|production-ready|prevents all fraud)\b|\bcertified\b", re.I)


def rows() -> dict[str, str]:
    out = {}
    for line in DOC.read_text().splitlines():
        m = re.match(r"\| (F(?:10|[1-9])|SEC-(?:0[1-9]|1[0-4])) \|", line)
        if m:
            out[m.group(1)] = line
    return out


def tracked() -> list[str]:
    return subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()


class RiskControlMatrix(unittest.TestCase):
    def test_SH_12_every_failure_family_and_threat_has_a_row(self):
        want = [f"F{i}" for i in range(1, 11)] + [f"SEC-{i:02d}" for i in range(1, 15)]
        self.assertEqual(sorted(rows(), key=want.index), want)

    def test_SH_12_every_row_links_evidence_or_states_its_gap(self):
        for rid, line in rows().items():
            cells = [c.strip() for c in line.strip("|").split("|")]
            evidence, result = cells[-2], cells[-1]
            self.assertTrue("`" in evidence or "**GAP**" in result, f"{rid}: no evidence and no stated gap")
            self.assertRegex(result, r"main|PR #\d+|\*\*GAP\*\*", f"{rid}: result says where it passes")

    def test_SH_12_every_cited_test_exists_here_or_names_its_pr(self):
        files = tracked()
        names = {Path(f).name for f in files} | {Path(f).stem for f in files} | set(files)
        missing = []
        for rid, line in rows().items():
            for ref in re.findall(r"`([^`]+)`", line):
                head = ref.split(".")[0] if re.match(r"^[A-Z][A-Za-z0-9_]+\.[A-Za-z_]", ref) else ref
                if not re.search(r"(Test|test_|_test\.rego|\.md$|\.spec\.ts$)", head):
                    continue  # a class or file named as a control, not as evidence
                if "*" in head:
                    if not any(Path(f).match(head) or re.fullmatch(head.replace("**/", ".*").replace("*", "[^/]*"), f) for f in files):
                        missing.append((rid, head))
                elif head in ELSEWHERE:
                    self.assertIn(ELSEWHERE[head], line, f"{rid}: {head} lives on {ELSEWHERE[head]}; say so")
                elif head not in names:
                    missing.append((rid, head))
        self.assertEqual(missing, [])

    def test_SH_12_claims_rule(self):
        text = DOC.read_text()
        self.assertIn("Mapping ≠ compliance", text)
        self.assertFalse(BANNED.findall(text.replace("not an assessment, attestation or certification", "")), BANNED.findall(text))
        self.assertNotRegex(text, r"REAL LLM RUN (result|finding)s? (show|prove)", "no LLM findings are cited")
        self.assertNotRegex(text, r"\bp99\s*[=<≤]", "no unmeasured p99")


if __name__ == "__main__":
    unittest.main()
