"""OM-15 §11 REQ-016 T-SEC-06 SEC-11: secret scanning is wired, proven to fire, and nothing secret-shaped is tracked.
Run: python3 -m unittest discover -s tests/kit -p 'test_om_15*'"""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github/workflows/ci.yml").read_text()
PRECOMMIT = (ROOT / ".pre-commit-config.yaml").read_text()


class Secrets(unittest.TestCase):
    def test_OM_15_precommit_runs_gitleaks_pinned(self):
        self.assertRegex(PRECOMMIT, r"repo: https://github.com/gitleaks/gitleaks\s+rev: v\d+\.\d+\.\d+\s+hooks:\s+- id: gitleaks")

    def test_OM_15_ci_scans_full_history_with_a_checksummed_binary(self):
        self.assertIn("fetch-depth: 0", CI)
        self.assertRegex(CI, r"GITLEAKS_SHA256: [0-9a-f]{64}")
        self.assertIn("sha256sum -c -", CI)
        self.assertRegex(CI, r"gitleaks git --redact")

    def test_OM_15_ci_proves_the_scanner_fires_on_a_planted_secret(self):
        """Negative control: a scanner that silently passes everything would also pass the real scan."""
        m = re.search(r"- name: Planted-secret control.*?(?=\n      - |\n  [a-z]|\Z)", CI, re.S)
        self.assertIsNotNone(m, "missing the planted-secret control step in ci.yml")
        step = m.group(0)
        self.assertIn("--no-git", step)
        self.assertIn("--redact", step)
        # gitleaks exits 1 on errors too, so a found leak gets its own code (2); 0 (nothing found), 1 (error) or
        # anything else must fail the job (contract-guardian, OM-15)
        self.assertIn("--exit-code 2", step)
        self.assertRegex(step, r'\[ "\$rc" -ne 2 \].*\n.*exit 1', "the step must FAIL unless gitleaks reports the leak")

    def test_OM_15_only_env_example_is_tracked(self):
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        bad = [f for f in tracked if re.search(r"(^|/)\.env(\.|$)", f) and not f.endswith(".env.example")
               or re.search(r"(\.jwk|\.pem|\.key|\.p12|\.jks)$", f) or f.startswith("secrets/")]
        self.assertEqual(bad, [])

    def test_OM_15_gitignore_covers_secret_material(self):
        ignore = (ROOT / ".gitignore").read_text().split()
        for pattern in (".env", ".env.*", "!.env.example", "*.pem", "*.key", "secrets/", "*.jwk"):
            self.assertIn(pattern, ignore, pattern)


if __name__ == "__main__":
    unittest.main()
