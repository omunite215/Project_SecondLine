"""OM-22 (§17 §21 REQ-011 REQ-014 REQ-015 T-EVAL-03 MET-12): the eval API draft for KG-21 that the console builds on.

Pins what the console relies on: the two replay modes stay distinct (ADR-007), every number carries provenance,
CIs say how they were made, rates are decimal strings, and the v1 skeleton routes are unchanged."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
C = ROOT / "packages/contracts"
API = (C / "openapi/eval.yaml").read_text()
load = lambda p: json.loads((C / p).read_text())  # noqa: E731


class EvalContract(unittest.TestCase):
    def test_OM_22_routes_for_campaigns_metrics_replay_and_export(self):
        for path in ("/v1/runs:", "/v1/runs/{run_id}/grade:", "/v1/campaigns:", "/v1/campaigns/{campaign_id}:",
                     "/v1/campaigns/{campaign_id}/runs:", "/v1/campaigns/{campaign_id}/metrics:",
                     "/v1/campaigns/{campaign_id}/export:", "/v1/campaigns/{campaign_id}/export.zip:",
                     "/v1/replays:", "/v1/replays/{replay_id}:"):
            self.assertIn(path, API)
        self.assertRegex(API, r"(?m)^  version: 1\.1\.0$")

    def test_OM_22_T_EVAL_03_replay_modes_are_exactly_the_two_of_adr_007(self):
        for f in ("eval/replay_request.schema.json", "eval/replay_job.schema.json"):
            self.assertEqual(load(f)["properties"]["mode"]["enum"], ["ACTION_REPLAY", "PAIRED_LIVE"], f)
        self.assertIn("snapshot_verified", load("eval/replay_job.schema.json")["required"])

    def test_OM_22_every_metric_campaign_and_replay_carries_provenance(self):
        prov = load("eval/campaign.schema.json")["$defs"]["provenance"]["enum"]
        self.assertEqual(prov, ["SIMULATED", "SCRIPTED", "REAL_LLM_RUN", "HYPOTHETICAL", "EXPLORATORY"])
        report = load("eval/metrics_report.schema.json")
        self.assertIn("provenance", report["required"])
        self.assertIn("provenance", report["properties"]["metrics"]["items"]["required"])
        self.assertIn("provenance", load("eval/campaign.schema.json")["required"])
        self.assertIn("provenance", load("eval/replay_job.schema.json")["required"])

    def test_OM_22_cis_name_their_method_and_rates_are_decimal_strings(self):
        report = load("eval/metrics_report.schema.json")
        self.assertEqual(report["properties"]["ci_method"]["const"], "cluster_bootstrap_by_scenario")
        m = report["properties"]["metrics"]["items"]["properties"]
        for k in ("estimate", "ci_low", "ci_high"):
            self.assertEqual(m[k]["$ref"], "../common.schema.json#/$defs/decimal", k)

    def test_OM_22_each_eval_schema_has_a_valid_example(self):
        named = {json.loads(p.read_text()).get("x-validates") for p in (C / "examples/eval").glob("*.json")}
        for f in (C / "eval").glob("*.schema.json"):
            self.assertIn(f"eval/{f.name}", named, f.name)

    def test_OM_22_no_outcome_before_graded(self):
        from jsonschema import Draft202012Validator
        from referencing import Registry, Resource
        reg = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in
                                        (json.loads(f.read_text()) for f in C.rglob("*.schema.json")) if "$id" in s)
        schema = load("eval/campaign_run.schema.json")
        v = Draft202012Validator(schema, registry=reg)
        run = {k: x for k, x in load("examples/eval/campaign_run.json").items() if k != "x-validates"}
        self.assertTrue(v.is_valid(run))
        self.assertFalse(v.is_valid({**run, "status": "RUNNING"}))  # outcome + state_hash before grading
        self.assertFalse(v.is_valid({k: x for k, x in run.items() if k != "outcome"}))  # GRADED needs an outcome
        no_result = {k: x for k, x in run.items() if k not in ("outcome", "state_hash")}
        self.assertTrue(v.is_valid({**no_result, "status": "RUNNING"}))

    def test_OM_22_rule_5_held_out_runs_and_replays_wait_for_the_analysis(self):
        for op in ("operationId: listCampaignRuns", "operationId: createReplay"):
            block = API.split(op, 1)[1].split("operationId:", 1)[0]
            self.assertIn("ANALYZED", block, op)
            self.assertIn("'409'", block, op)

    def test_OM_22_contract_version_bumped_and_noted(self):
        self.assertTrue(re.fullmatch(r"2\.(1[4-9]|[2-9]\d)\.\d+\n?", (C / "VERSION").read_text()))
        self.assertIn("2.14.0 (OM-22", (C / "CLAUDE.md").read_text())


if __name__ == "__main__":
    unittest.main()
