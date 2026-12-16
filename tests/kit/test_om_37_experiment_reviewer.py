"""OM-37 (ADR-014 Addendum C, KG-17 pilot rules-under-full run): the SCRIPTED approve-all reviewer is the H2 `full`
reviewer, but the ledger route is off by default and no stack turned it on, so a held action could never be approved
(2/20 rules-full units FAILED_ERROR). It is on only on the experiment stack: `make up PROFILES="... experiment"` adds
infra/compose/experiment.yml. The default and demo stacks keep it off (the demo shows human maker-checker)."""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "infra/compose/docker-compose.yml"
OVERLAY = ROOT / "infra/compose/experiment.yml"
FLAG = "LEDGER_APPROVALS_SCRIPTED_CHECKER_ENABLED"


class ExperimentReviewer(unittest.TestCase):
    def test_OM_37_overlay_enables_only_the_scripted_checker(self):
        doc = yaml.safe_load(OVERLAY.read_text())
        self.assertEqual(set(doc["services"]), {"ledger", "sl-supervisor"})  # touches nothing else
        self.assertEqual(doc["services"]["ledger"], {"environment": {FLAG: "true"}})

    def test_OM_38_campaign_stack_has_no_i9_escape_hatch(self):
        # ADR-014 Addendum G (#247 review): on the campaign stack the supervisor must refuse to start unless I9 can
        # really run, instead of silently running without it under the base file's SL_SUPERVISOR_I9=not_evaluated.
        doc = yaml.safe_load(OVERLAY.read_text())
        self.assertEqual(doc["services"]["sl-supervisor"], {"environment": {"SL_SUPERVISOR_I9": ""}})
        base = set(yaml.safe_load(BASE.read_text())["services"])
        self.assertLessEqual(set(doc["services"]), base)  # an override, never a new (empty) service

    def test_OM_37_default_stack_keeps_it_off(self):
        ledger = yaml.safe_load(BASE.read_text())["services"]["ledger"]
        env = ledger.get("environment") or {}
        self.assertNotIn(FLAG, env if isinstance(env, dict) else {e.split("=")[0]: e for e in env})

    def test_OM_37_make_up_adds_the_overlay_only_for_the_experiment_profile(self):
        mk = (ROOT / "Makefile").read_text()
        up = mk.split("\nup:", 1)[1].split("\n\n", 1)[0]
        self.assertIn("$(if $(filter experiment,$(PROFILES)),-f infra/compose/experiment.yml)", up)
        self.assertIn("$(filter-out experiment,$(PROFILES))", up)  # not a compose profile: no services carry it
        for target in ("demo-up", "demo-run", "demo-test"):
            m = re.search(rf"\n{target}:.*?(?=\n[a-z][a-z0-9-]*:|\Z)", mk, re.S)
            if m:  # the demo approves through the review realm (scripts/demo.py), never the scripted route
                self.assertNotIn("experiment.yml", m.group(0), target)
                self.assertIsNone(re.search(r"PROFILES=[^\n]*\bexperiment\b", m.group(0)), target)
        demo_up = re.search(r"\ndemo-up:.*?(?=\n[a-z][a-z0-9-]*:|\Z)", mk, re.S).group(0)
        self.assertNotRegex(demo_up, r"\bexperiment\b")


if __name__ == "__main__":
    unittest.main()
