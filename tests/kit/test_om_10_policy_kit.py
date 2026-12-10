"""OM-10 §11 SEC-03 SEC-04: kit guards for the OPA bundle (stdlib only).
Run: python3 -m unittest discover -s tests/kit -p 'test_om_10*'"""
import importlib.util
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ci = _load("ci_changes")
ob = _load("opa_bundle")


class PolicyKit(unittest.TestCase):
    def test_OM_10_policy_paths_run_the_policy_job(self):
        for p in ("infra/opa/policies/secondline/decision.rego", "infra/opa/system/authz.rego", "scripts/opa_bundle.py"):
            with self.subTest(p=p):
                self.assertTrue(ci.classify([p])["policy"])
        self.assertFalse(ci.classify(["docs/README.md"])["policy"])

    def test_OM_10_committed_bundle_hash_is_fresh(self):
        self.assertEqual(ob.META.read_text(), ob.meta(), "run python3 scripts/opa_bundle.py")

    def test_OM_10_hash_covers_policy_and_data_but_not_tests(self):
        names = [f.relative_to(ob.BUNDLE).as_posix() for f in ob.bundle_files()]
        self.assertIn("secondline/decision.rego", names)
        self.assertIn("secondline/data.json", names)
        self.assertIn(".manifest", names)
        self.assertFalse([n for n in names if n.endswith("_test.rego") or n.startswith("secondline/meta/")])

    def test_OM_10_any_policy_edit_changes_the_hash(self):
        with tempfile.TemporaryDirectory() as t:
            copy = Path(t) / "policies"
            shutil.copytree(ob.BUNDLE, copy)
            before = ob.bundle_hash(copy)
            f = copy / "secondline" / "data.json"
            f.write_text(f.read_text().replace('"denial_burst": 3', '"denial_burst": 4'))
            self.assertNotEqual(before, ob.bundle_hash(copy))

    def test_OM_10_compose_runs_opa_with_authz_and_read_only_bundles(self):
        compose = (ROOT / "infra/compose/docker-compose.yml").read_text()
        block = compose[compose.index("\n  opa:"):compose.index("\n  # ----", compose.index("\n  opa:"))]
        self.assertIn('"--authorization=basic"', block)
        self.assertIn('"--ignore=*_test.rego"', block)
        self.assertRegex(block, r'"/policy/policies",\s*"/policy/system"')
        self.assertRegex(block, r"\.\./opa:/policy:ro")

    def test_OM_10_make_test_policy_uses_the_compose_opa_image(self):
        mk = (ROOT / "Makefile").read_text()
        lines = mk[mk.index("test-policy:"):].splitlines()
        rule = "\n".join([lines[0]] + [ln for ln in __import__("itertools").takewhile(lambda x: x.startswith("\t"), lines[1:])])
        self.assertNotIn("todo", rule)
        self.assertIn("opa", rule)
        img = re.search(r"image: (openpolicyagent/opa:\S+)", (ROOT / "infra/compose/docker-compose.yml").read_text())
        self.assertIsNotNone(img)


if __name__ == "__main__":
    unittest.main()
