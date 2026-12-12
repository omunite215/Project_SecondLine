"""OM-19 §18 REQ-014 T-SWE-04: the k6 load harness replays a SCRIPTED mix of real §10 tools against fresh namespaces,
passes only the two operator tokens into k6, and reports SIMULATED numbers with no SLA language. Also: secret files
are bind-mounted so a missing one fails `up` (Docker would otherwise create an empty directory in its place)."""
from __future__ import annotations

import json
import re
import sys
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

    def test_OM_19_every_call_names_data_the_bundle_has_and_a_routed_tool(self):
        # The first 2-minute run answered 403 on read_fx_snapshot / read_reference_data (the bundle had no rate and
        # no such record) and 503 on get_action_status (not routed yet): a mix must measure answers, not refusals.
        b, tools = FIX["bundle"], FIX["tools"]
        fx = tools["read_fx_snapshot"]
        self.assertIn((fx["base"], fx["quote"], fx["as_of_date"]),
                      {(r["base"], r["quote"], r["as_of"]) for r in b["fx_rates"]})
        known = {c["counterparty_id"] for c in b["counterparties"]} | {e["record_id"] for e in b["evidence"]
                                                                      if e.get("kind") == "SSI_RECORD"}
        self.assertIn(tools["read_reference_data"]["record_id"], known)
        routes = (ROOT / "services/gateway/src/main/java/com/secondline/gateway/route/ToolRoutes.java").read_text()
        for name in FIX["episode"]:
            self.assertNotRegex(routes, rf'"{name}" -> unrouted', name)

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
    # Docker Desktop creates a missing bind source as an empty root-owned directory for every syntax
    # (short, long, and compose `secrets:`; `bind: {create_host_path: false}` is refused outright with
    # "is not a shared mount"). So the guard is a preflight before `up`, not a compose option.
    def test_OM_19_secret_mounts_are_read_only_and_checked_before_up(self):
        mounts = re.findall(r"^\s*- .*secrets/[\w.-]+.*$", COMPOSE, re.M)
        self.assertTrue(mounts)
        for m in mounts:
            self.assertRegex(m, r"read_only: true|:ro\b", m)
            self.assertNotIn("create_host_path", m, m)
        up = re.search(r"^up:.*?(?=^\S)", MAKE, re.M | re.S).group(0)
        self.assertIn("scripts/check_secrets.py", up)

    def test_OM_19_preflight_refuses_a_missing_or_directory_key(self):
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "infra/compose").mkdir(parents=True)
            (root / "secrets").mkdir()
            (root / "infra/compose/docker-compose.yml").write_text(
                "services:\n  a:\n    volumes:\n"
                "      - {type: bind, source: ../../secrets/a.jwk, target: /run/secrets/a.jwk, read_only: true}\n"
                "      - {type: bind, source: ../../secrets/b.pub.jwk, target: /run/secrets/b.pub.jwk, read_only: true}\n")
            run = lambda: subprocess.run([sys.executable, str(ROOT / "scripts/check_secrets.py"), "--root", d],
                                         capture_output=True, text=True)
            r = run()
            self.assertEqual(r.returncode, 1)
            self.assertIn("secrets/a.jwk is missing", r.stdout + r.stderr)
            (root / "secrets/a.jwk").write_text("{}")
            (root / "secrets/b.pub.jwk").mkdir()
            r = run()
            self.assertEqual(r.returncode, 1)
            self.assertIn("secrets/b.pub.jwk is a directory", r.stdout + r.stderr)
            self.assertIn("make bootstrap", r.stdout + r.stderr)
            (root / "secrets/b.pub.jwk").rmdir()
            (root / "secrets/b.pub.jwk").write_text("{}")
            self.assertEqual(run().returncode, 0)


if __name__ == "__main__":
    unittest.main()
