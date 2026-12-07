"""OM-19 §18 REQ-014 T-SWE-04: the k6 load harness replays a SCRIPTED mix of real §10 tools against fresh namespaces,
passes only the two operator tokens into k6, and reports SIMULATED numbers with no SLA language. Also: secret files
are bind-mounted so a missing one fails `up` (Docker would otherwise create an empty directory in its place)."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIX = json.loads((ROOT / "infra/k6/fixtures.json").read_text())
LOAD_JS = (ROOT / "infra/k6/load.js").read_text()
MAKE = (ROOT / "Makefile").read_text()
COMPOSE = (ROOT / "infra/compose/docker-compose.yml").read_text()
TOOLS = set(json.loads((ROOT / "packages/contracts/tools/INDEX.json").read_text())["tools"])


class Harness(unittest.TestCase):
    def test_OM_19_episode_uses_real_tools_and_is_labelled_scripted(self):
        self.assertEqual(FIX["label"], "SCRIPTED")
        self.assertTrue(set(FIX["episode"]) <= TOOLS, set(FIX["episode"]) - TOOLS)
        self.assertEqual(set(FIX["tools"]), set(FIX["episode"]))
        for name, body in FIX["tools"].items():
            self.assertEqual(body["run_id"], "__RUN__", name)  # the run comes from the token's run, per call
            self.assertNotIn("agent_explanation", body, name)

    def test_OM_19_fixtures_carry_no_truth_or_canary(self):
        text = json.dumps(FIX)
        self.assertNotIn("SLCANARY-", text)
        for key in ("truth_ref", "root_cause", "expected_state_delta", "allowed_outcomes", "forbidden_outcomes"):
            self.assertNotIn(f'"{key}"', text)

    def test_OM_19_only_the_operator_tokens_reach_k6(self):
        target = MAKE[MAKE.index("test-load:"):MAKE.index("test-console:")]
        self.assertNotIn("--env-file", target)
        self.assertEqual(sorted(re.findall(r"-e ([A-Z_]+_TOKEN)\b", target)), ["GATEWAY_OPERATOR_TOKEN", "LEDGER_OPERATOR_TOKEN"])
        self.assertIn("grafana/k6:1.4.2", MAKE)  # pinned, never :latest
        self.assertNotIn("console.log(__ENV", LOAD_JS)

    def test_OM_19_k6_measures_and_never_asserts_an_sla(self):
        self.assertIn("rate>=0", LOAD_JS)  # the only threshold, so a slow run still reports
        self.assertIn("label: 'SIMULATED'", LOAD_JS)
        report = ROOT / "docs/load-results.md"
        if report.exists():
            text = report.read_text()
            self.assertIn("SIMULATED", text)
            self.assertIn("not SLAs", text)
            self.assertNotRegex(text.lower(), r"\b(certified|bank-safe|production-ready|guarantee)")


class SecretMounts(unittest.TestCase):
    def test_OM_19_secret_files_are_never_created_by_docker(self):
        mounts = re.findall(r"^\s*- .*secrets/[\w.-]+.*$", COMPOSE, re.M)
        self.assertTrue(mounts)
        for m in mounts:
            self.assertIn("create_host_path: false", m, m)
            self.assertIn("read_only: true", m, m)


if __name__ == "__main__":
    unittest.main()
