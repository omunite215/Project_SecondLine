"""KG-10 S1/S4/S10 (§7 §10 §25 U2, REQ-004): the serving config carries no secrets, the bake-off protocol is
committed before any run, and the Explorer serving manifest refuses placeholders or a mismatched model.
Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""

import importlib.util
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROFILES = ROOT / "experiments/models/profiles.toml"
SBATCH = ROOT / "infra/hpc/vllm.sbatch"
TEMPLATE = ROOT / "infra/hpc/vllm.sbatch.template"
PROTOCOL = ROOT / "docs/plans/evidence/KG-10-bakeoff/PROTOCOL.md"
SECRETISH = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|sk-ant-|hf_[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|Bearer\s|HF_TOKEN=)"
)


def _manifest_mod():
    spec = importlib.util.spec_from_file_location("serving_manifest", ROOT / "scripts/serving_manifest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FILLED = """#!/bin/bash
#SBATCH --partition=gpu
#SBATCH --gres=gpu:a100:1
SIF=/scratch/$USER/sif/vllm-0.0.0.sif
MODEL=org/model-8b-instruct
REVISION=0123456789abcdef0123456789abcdef01234567
PARSER=hermes
apptainer exec --nv "$SIF" vllm serve "$MODEL" --revision "$REVISION" --max-model-len 16384 --seed 0
"""


class Serving(unittest.TestCase):
    def test_KG_10_profiles_hold_no_secrets_and_frontier_cap_ships_unset(self):
        text = PROFILES.read_text(encoding="utf-8")
        self.assertIsNone(SECRETISH.search(text))
        prof = tomllib.loads(text)["profiles"]
        self.assertEqual(prof["frontier-claude"]["spend_cap_usd"], "", "Kunal sets the cap; it ships unset")
        self.assertRegex(prof["frontier-claude"]["key_env"], r"^[A-Z][A-Z0-9_]*$")
        for name, p in prof.items():
            for k in ("price_input_per_mtok", "price_output_per_mtok", "spend_cap_usd"):
                if k in p:
                    self.assertIsInstance(p[k], str, f"{name}.{k}: money is a decimal string")

    def test_KG_10_bakeoff_protocol_committed_before_any_run(self):
        text = PROTOCOL.read_text(encoding="utf-8")
        self.assertIn("written before any bake-off run", text)
        self.assertIn("never computed for selection", text)
        for rule in ("95%", "10%", "3,000", "300", "repeat divergence"):
            self.assertIn(rule, text)
        # S6 (review #117 / KG-15 E11): an infra failure is a fresh retry (new ns, same seed, at most 3 attempts,
        # then FAILED_INFRA, excluded and counted), never a checkpoint resume.
        for rule in ("fresh retry", "same seed", "FAILED_INFRA", "never resumed from a checkpoint"):
            self.assertIn(rule, text)
        self.assertNotIn("is resumed or rerun", text)
        results = PROTOCOL.parent / "results.md"
        runs = PROTOCOL.parent / "runs"
        if results.exists() or runs.exists():  # once results land, the protocol must predate them in git
            self.skipTest("results present: ordering is checked in review (git log)")

    def test_KG_10_template_kept_and_filled_sbatch_has_no_placeholders_or_secrets(self):
        self.assertTrue(TEMPLATE.is_file())
        if not SBATCH.exists():
            self.skipTest("infra/hpc/vllm.sbatch not filled yet (PLANNED: Kunal fills it, S4)")
        text = SBATCH.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"<[^>\n]+>", text), "placeholder left in vllm.sbatch")
        self.assertIsNone(SECRETISH.search(text), "secret-like string in vllm.sbatch")

    def test_KG_10_serving_manifest_builds_from_a_filled_job(self):
        mod = _manifest_mod()
        doc = mod.build(FILLED, "node=c2001 job=123", {"data": [{"id": "org/model-8b-instruct"}]}, "a" * 64)
        self.assertEqual(doc["weights_revision"], "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(doc["slurm"], {"job_id": "123", "node": "c2001", "partition": "gpu", "gres": "gpu:a100:1"})
        self.assertEqual(doc["vllm"], {"max_model_len": "16384", "seed": "0"})
        # Review #122: only the project's status labels (SCRIPTED/SIMULATED/REAL LLM RUN/VERIFY/PLANNED).
        self.assertTrue(doc["label"].startswith("VERIFY "), doc["label"])

    def test_KG_10_serving_manifest_refuses_placeholder_mismatch_or_bad_hash(self):
        mod = _manifest_mod()
        ok_models = {"data": [{"id": "org/model-8b-instruct"}]}
        with self.assertRaisesRegex(ValueError, "placeholder"):
            mod.build(TEMPLATE.read_text(), "node=a job=1", ok_models, "a" * 64)
        with self.assertRaisesRegex(ValueError, "serves"):
            mod.build(FILLED, "node=a job=1", {"data": [{"id": "other/model"}]}, "a" * 64)
        with self.assertRaisesRegex(ValueError, "sha256"):
            mod.build(FILLED, "node=a job=1", ok_models, "nothex")
        with self.assertRaisesRegex(ValueError, "job log"):
            mod.build(FILLED, "no node line", ok_models, "a" * 64)

    def test_KG_10_serving_manifest_refuses_mutable_aliases(self):
        """Kunal's #173 sign-off: immutable model revisions only, in both the Explorer and the hosted manifest."""
        mod = _manifest_mod()
        ok_models = {"data": [{"id": "org/model-8b-instruct"}]}
        latest = FILLED.replace("REVISION=0123456789abcdef0123456789abcdef01234567", "REVISION=latest")
        with self.assertRaisesRegex(ValueError, "mutable alias"):
            mod.build(latest, "node=a job=1", ok_models, "a" * 64)
        rec = {"sampling": "temperature=0,top_p=1", "seed_support": "VERIFY", "max_context": "16384",
               "tool_call_mode": "json_schema"}
        doc = mod.build_hosted("org/model-8b-instruct", "2026-11-20", "prov", ok_models, rec)
        self.assertEqual((doc["stack"], doc["model_revision"]), ("hosted-openweight", "2026-11-20"))
        self.assertTrue(doc["label"].startswith("VERIFY "))
        for model, rev in (("org/model:latest", "2026-11-20"), ("org/model-8b-instruct", "stable")):
            with self.assertRaisesRegex(ValueError, "mutable alias"):
                mod.build_hosted(model, rev, "prov", {"data": [{"id": model}]}, rec)
        with self.assertRaisesRegex(ValueError, "must record"):
            mod.build_hosted("org/model-8b-instruct", "2026-11-20", "prov", ok_models, {"sampling": "x"})
        with self.assertRaisesRegex(ValueError, "serves"):
            mod.build_hosted("org/model-8b-instruct", "2026-11-20", "prov", {"data": [{"id": "x"}]}, rec)


if __name__ == "__main__":
    unittest.main()



class FreezeAndAliases(unittest.TestCase):
    def test_KG_10_S14_REQ_007_freeze_lists_the_hosted_confirmatory_stack(self):
        """Review #191 (3) / condition 4: the confirmatory serving stack fixed at the KG-16 freeze is the hosted
        open-weight profile (plus frontier), never the Explorer profile while Explorer is down."""
        cfg = tomllib.loads((ROOT / "experiments/prereg/freeze.toml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["profiles"], ["hosted-openweight", "frontier-claude"])

    def test_KG_10_S10_REQ_004_one_mutable_alias_rule_in_manifest_and_profiles(self):
        """Review #191 nit: serving_manifest.py and the profile loader refuse exactly the same aliases."""
        pat = re.compile(r'MUTABLE_ALIAS = re\.compile\((r"[^"]+")\)')
        a = pat.findall((ROOT / "scripts/serving_manifest.py").read_text(encoding="utf-8"))
        b = pat.findall((ROOT / "services/agent/src/sl_agent/llm/profiles.py").read_text(encoding="utf-8"))
        self.assertEqual(len(a), 1)
        self.assertEqual(len(b), 1)
        self.assertEqual(a, b)
