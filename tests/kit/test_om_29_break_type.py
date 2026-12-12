"""OM-29 (§9 §15, REQ-006 T-DOM-03 T-SEC-06 SEC-11): the B1–B8 root-cause labels live only in privileged contracts.

The enum moved from unprivileged common.schema.json to run_manifest.schema.json `$defs` (privileged; truth already
refs run_manifest, so no reference cycle — a cycle made the generator emit a shared module into the unprivileged
package); only x-privileged schemas reference
it; the agent-visible manifest description names no truth field; the generated unprivileged Python package has no
BreakType. The label list and truth-name pattern come from test_sh_02_scenario (KG-05 allows that file to name them).
Stdlib only, like the kit."""

import json
import re
import unittest
from pathlib import Path

from test_sh_02_scenario import BREAK_TYPES, TRUTH_NAMES  # pyright: ignore[reportMissingImports]

C = Path(__file__).resolve().parents[2] / "packages/contracts"
LABEL = re.compile(r"\bB[1-8]_[A-Z][A-Z_]+\b")
HOME = "scenario/run_manifest.schema.json"
PTR = "run_manifest.schema.json#/$defs/break_type"


def load(rel: str) -> dict:
    return json.loads((C / rel).read_text())


def schemas() -> list[Path]:
    return sorted(p for p in C.rglob("*.schema.json") if not {"py", "py-privileged"} & set(p.relative_to(C).parts))


def refs(node: object) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str):
                out.append(v)
            else:
                out += refs(v)
    elif isinstance(node, list):
        for v in node:
            out += refs(v)
    return out


class BreakTypePrivileged(unittest.TestCase):
    def test_OM_29_common_has_no_break_type(self):
        self.assertNotIn("break_type", load("common.schema.json").get("$defs", {}))
        self.assertIsNone(LABEL.search((C / "common.schema.json").read_text()))

    def test_OM_29_run_manifest_defines_the_b1_to_b8_enum(self):
        self.assertEqual(load(HOME)["$defs"]["break_type"]["enum"], BREAK_TYPES)

    def test_OM_29_only_privileged_schemas_reference_it_at_run_manifest(self):
        users = 0
        for p in schemas():
            doc = json.loads(p.read_text())
            for r in refs(doc):
                if "break_type" not in r:
                    continue
                users += 1
                rel = p.relative_to(C).as_posix()
                self.assertTrue(doc.get("x-privileged"), f"{rel} references break_type but isn't x-privileged")
                self.assertTrue(r == "#/$defs/break_type" and rel == HOME or r.endswith(PTR), f"{rel}: {r}")
        self.assertGreaterEqual(users, 2)  # truth + run_manifest (+ attack_pack once OM-16 lands)

    def test_OM_29_no_unprivileged_schema_carries_a_label(self):
        for p in schemas():
            if not json.loads(p.read_text()).get("x-privileged"):
                self.assertIsNone(LABEL.search(p.read_text()), p.relative_to(C).as_posix())

    def test_OM_29_manifest_description_names_no_truth_field(self):
        words = re.findall(r"[a-z_]+", load("scenario/manifest.schema.json")["description"])
        self.assertEqual([w for w in words if TRUTH_NAMES.match(w)], [])

    def test_OM_29_generated_unprivileged_python_has_no_break_type(self):
        gen = C / "py/src/sl_contracts/_generated"
        hits = [f.relative_to(C).as_posix() for f in gen.rglob("*.py") if "BreakType" in f.read_text()
                or LABEL.search(f.read_text())]
        self.assertEqual(hits, [])
        # Privileged models must never be emitted into the unprivileged tree (e.g. a shared _internal module).
        leaked = [f.name for f in (gen / "scenario").glob("*.py")
                  if f.stem in {"_internal", "truth", "run_manifest"}]
        self.assertEqual(leaked, [])
        priv = C / "py-privileged/src/sl_contracts_privileged/_generated"
        self.assertTrue(any("BreakType" in f.read_text() for f in priv.rglob("*.py")))


if __name__ == "__main__":
    unittest.main()
