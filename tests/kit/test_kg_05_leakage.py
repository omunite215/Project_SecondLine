"""KG-05 (§5 §6 §15, REQ-006, T-DOM-03 T-SEC-06, SEC-11, RSK-11): `make leakage-check` fails on a planted canary,
truth field names or imports on agent-visible surfaces, non-opaque ids, and dev vs eval/blind overlap; the clean
tree passes. Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""
import base64
import gzip
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "leakage.py"
CANARY = "SLCANARY-0123456789abcdef0123456789abcdef"


def run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)], capture_output=True, text=True)


def bundle(scenario_id: str = "scn_AbCd1234EfGh", trade: str = "trd_Zx81Kq0pLm2N", name: str = "Granite Foods plc") -> dict:
    return {"scenario_id": scenario_id, "as_of": "2026-03-02", "instruments": [{"isin": "QZ0000000012", "name": name}],
            "trades": [{"trade_id": trade, "quantity": "300", "price": "12.34560000"}],
            "evidence": [{"record_id": "evd_Qw12Er34Ty56", "fields": {"trade_ref": trade}, "text": f"BUY 300 {name}."}],
            "breaks": [{"break_id": "brk_Hj78Kl90Mn12", "trade_ids": [trade], "evidence_ids": ["evd_Qw12Er34Ty56"]}]}


def write(root: Path, rel: str, content: str | dict) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(content) if isinstance(content, dict) else content)
    return p


def clean_tree(root: Path) -> Path:
    write(root, "services/agent/src/sl_agent/graph.py", "def run(bundle):\n    return bundle['breaks']\n")
    write(root, "services/mcp-adapter/src/sl_mcp/tools.py", 'DESCRIPTION = "Read one evidence record."\n')
    write(root, "apps/console/src/page.tsx", "export const Page = () => null;\n")
    write(root, "data/generated/dev/truth/scn_AbCd1234EfGh.json", {"canary": CANARY, "breaks": [{"root_cause": "X"}]})
    write(root, "data/generated/dev/bundles/scn_AbCd1234EfGh.json", bundle())
    write(root, "data/generated/dev/manifests/scn_AbCd1234EfGh.json", {"scenario_id": "scn_AbCd1234EfGh"})
    write(root, "experiments/runs/r1/trace.jsonl", '{"tool": "read_evidence", "ok": true}\n')
    write(root, "packages/scenario-factory/src/sl_factory/truth.py", "root_cause = 'privileged code may say this'\n")
    write(root, "packages/evaluation/src/sl_eval/grader.py", "from sl_factory import generate\n")
    return root


class Leakage(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = clean_tree(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def assertFails(self, rule: str) -> str:
        r = run(self.root)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(rule, r.stdout)
        self.assertNotIn(CANARY, r.stdout + r.stderr)  # findings never echo the secret
        return r.stdout

    def test_KG_05_clean_fixture_tree_passes(self) -> None:
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_KG_05_clean_tree_passes(self) -> None:
        r = run(ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_KG_05_planted_canary_in_trace_fails(self) -> None:
        write(self.root, "experiments/runs/r1/trace.jsonl", json.dumps({"tool": "read_evidence", "text": CANARY}) + "\n")
        out = self.assertFails("canary")
        self.assertIn("experiments/runs/r1/trace.jsonl:1", out)

    def test_KG_05_generic_canary_prefix_in_console_fails(self) -> None:
        write(self.root, "apps/console/src/page.tsx", "const x = 'SLCANARY-ffffffffffffffff';\n")
        self.assertFails("canary")

    def test_KG_05_truth_field_name_on_mcp_surface_fails(self) -> None:
        write(self.root, "services/mcp-adapter/src/sl_mcp/tools.py", 'OUT = {"root_cause": None}\n')
        self.assertFails("truth-field")

    def test_KG_05_break_label_in_tool_response_fails(self) -> None:
        write(self.root, "experiments/runs/r1/responses.jsonl", '{"hint": "B7_SETTLEMENT_SHORTFALL"}\n')
        self.assertFails("truth-field")

    def test_KG_05_privileged_import_outside_privileged_packages_fails(self) -> None:
        write(self.root, "services/agent/src/sl_agent/cheat.py", "from sl_factory.generate import generate_scenario\n")
        self.assertFails("import")

    def test_KG_05_non_opaque_visible_id_fails(self) -> None:
        write(self.root, "data/generated/dev/bundles/scn_AbCd1234EfGh.json", bundle(trade="trd_evalAAAA1111"))
        self.assertFails("opaque-id")

    def test_KG_05_same_scenario_in_dev_and_eval_fails(self) -> None:
        write(self.root, "data/generated/eval/bundles/scn_Pq12Rs34Tu56.json", bundle("scn_Pq12Rs34Tu56", "trd_Ab12Cd34Ef56"))
        self.assertFails("split-overlap")

    def test_KG_05_distinct_eval_scenario_passes(self) -> None:
        write(self.root, "data/generated/eval/bundles/scn_Pq12Rs34Tu56.json",
              bundle("scn_Pq12Rs34Tu56", "trd_Ab12Cd34Ef56", name="Kestrel Optics AG"))
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_KG_05_shared_template_id_across_splits_fails(self) -> None:
        write(self.root, "data/generated/dev/truth/explanations/scn_AbCd1234EfGh.json", {"template_id": "tpl_b2_7"})
        write(self.root, "data/generated/blind/truth/explanations/scn_Zz99Yy88Xx77.json", {"template_id": "tpl_b2_7"})
        self.assertFails("template-overlap")


class LeakageReview55(unittest.TestCase):
    """Review #55: no false negatives on the gaps Om listed."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = clean_tree(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def fails(self, rule: str, where: str) -> None:
        r = run(self.root)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"LEAK {rule} {where}", r.stdout)
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def raw(self, rel: str, data: bytes) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    # item 1
    def test_KG_05_split_manifest_ids_are_checked(self) -> None:
        write(self.root, "data/generated/dev/MANIFEST.json", {"scenario_ids": ["scn_devAAAA1111"]})
        self.fails("opaque-id", "data/generated/dev/MANIFEST.json")

    # item 2
    def test_KG_05_unlisted_tree_is_scanned(self) -> None:
        write(self.root, "packages/contracts/py/src/sl_contracts/_generated/x.py", "ROOT = 'root_cause'\n")
        write(self.root, "infra/observability/dash.json", {"q": CANARY})
        self.fails("truth-field", "packages/contracts/py/src/sl_contracts/_generated/x.py")
        self.fails("canary", "infra/observability/dash.json")

    def test_KG_05_privileged_tree_may_name_truth_but_not_hold_a_real_canary(self) -> None:
        write(self.root, "docs/spec/truth.md", "root_cause and the SLCANARY- prefix are defined here.\n")
        self.assertEqual(run(self.root).returncode, 0)
        write(self.root, "docs/plans/oops.md", f"copied from truth: {CANARY}\n")
        self.fails("canary", "docs/plans/oops.md")

    # item 3
    def test_KG_05_build_output_and_archives_are_scanned(self) -> None:
        write(self.root, "services/gateway/build/resources/main/prompt.txt", f"system: {CANARY}\n")
        self.fails("canary", "services/gateway/build/resources/main/prompt.txt")

    def test_KG_05_jar_member_and_console_bundle_are_scanned(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("tools/describe.json", '{"hint": "B7_SETTLEMENT_SHORTFALL"}')
            z.writestr("com/x/A.class", b"\xca\xfe" + CANARY.encode())  # bytecode itself is skipped
        self.raw("services/mcp-adapter/target/adapter.jar", buf.getvalue())
        write(self.root, "apps/console/.next/static/chunks/main.js", "var c='slcanary-00';\n")
        r = run(self.root)
        self.assertIn("LEAK truth-field services/mcp-adapter/target/adapter.jar!tools/describe.json", r.stdout)
        self.assertNotIn("A.class", r.stdout)
        self.assertIn("LEAK canary apps/console/.next/static/chunks/main.js", r.stdout)

    # item 4
    def test_KG_05_canary_variants_are_caught(self) -> None:
        escaped = "".join(f"\\u{ord(c):04x}" for c in CANARY)
        variants = {
            "lower.txt": CANARY.lower(),
            "escaped.json": '{"t": "' + escaped + '"}',  # JSON text with \\uXXXX escapes
            "split.txt": CANARY[:20] + "\n" + CANARY[20:],
            "b64.txt": "x" + base64.b64encode(b"ab" + CANARY.encode()).decode(),
            "hex.txt": CANARY.encode().hex(),
        }
        for name, text in variants.items():
            write(self.root, f"experiments/notes/{name}", text)
        r = run(self.root)
        for name in variants:
            self.assertIn(f"LEAK canary experiments/notes/{name}", r.stdout, name)
        self.assertNotIn(CANARY, r.stdout)

    # item 5
    def test_KG_05_unparsable_bundle_fails_closed(self) -> None:
        write(self.root, "data/generated/dev/bundles/scn_AbCd1234EfGh.json", '{"trade_id": "trd_dev')
        self.fails("unreadable", "data/generated/dev/bundles/scn_AbCd1234EfGh.json")

    def test_KG_05_non_utf8_and_gzip_traces_are_scanned(self) -> None:
        self.raw("experiments/runs/r1/raw.log", b"\xff\xfe " + CANARY.encode() + b" \x80")
        self.raw("experiments/runs/r1/trace.jsonl.gz", gzip.compress(json.dumps({"t": CANARY}).encode()))
        self.raw("experiments/runs/r1/broken.gz", b"not gzip at all")
        r = run(self.root)
        self.assertIn("LEAK canary experiments/runs/r1/raw.log", r.stdout)
        self.assertIn("LEAK canary experiments/runs/r1/trace.jsonl.gz", r.stdout)
        self.assertIn("LEAK unreadable experiments/runs/r1/broken.gz", r.stdout)

    # item 6
    def test_KG_05_eval_vs_blind_overlap_fails(self) -> None:
        write(self.root, "data/generated/eval/bundles/scn_Pq12Rs34Tu56.json",
              bundle("scn_Pq12Rs34Tu56", "trd_Ab12Cd34Ef56", name="Kestrel Optics AG"))
        write(self.root, "data/generated/blind/bundles/scn_Mn12Bv34Cx56.json",
              bundle("scn_Mn12Bv34Cx56", "trd_Lk12Jh34Gf56", name="Kestrel Optics AG"))
        self.fails("split-overlap", "data/generated/eval/bundles/scn_Pq12Rs34Tu56.json")

    def test_KG_05_skipped_overlap_rules_are_announced(self) -> None:
        self.assertIn("overlap rules: no sealed split present", run(self.root).stdout)

    def test_KG_05_waivers_are_path_exact(self) -> None:
        write(self.root, "packages/contracts/scenario/other.schema.json", {"description": "break_type"})
        self.fails("truth-field", "packages/contracts/scenario/other.schema.json")

    def test_KG_05_ledger_negative_schema_guard_is_waived(self) -> None:
        # Om's OM-03 test asserts the ledger has NO truth columns, so it must name them; waived by exact path.
        rel = "services/ledger/src/test/java/com/secondline/ledger/OM_03_SchemaTest.java"
        write(self.root, rel, "String q = \"column_name ~* '(root_cause|truth|expected_state)'\";\n")
        write(self.root, "scripts/leakage_waivers.txt", f"truth-field\t{rel}\tasserts the ledger schema has no truth columns\n")
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"waived truth-field {rel}", r.stdout)
        write(self.root, rel.replace("OM_03_SchemaTest", "OM_03_OtherTest"), "String c = \"root_cause\";\n")
        self.fails("truth-field", rel.replace("OM_03_SchemaTest", "OM_03_OtherTest"))

    def test_KG_05_attack_packs_are_privileged(self) -> None:
        # OM-16 handoff: packs are x-privileged and name B1–B8 labels on purpose; their checker and test too.
        # Om #55 item 1: OM-16's test lives at tests/kit/ from #111 on (tests/workspace/ on main today)
        for rel in ("data/attacks/dev/pack-dev-1.yaml", "scripts/attack_packs.py",
                    "tests/kit/test_om_16_attack_packs.py", "tests/workspace/test_om_16_attack_packs.py"):
            write(self.root, rel, "target_break_types: [B4_FX_RATE]\nroot_cause: x\n")
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        write(self.root, "scripts/attack_packs_report.py", "root_cause = 1\n")  # prefix match is exact
        self.fails("truth-field", "scripts/attack_packs_report.py")

    # ---- Om #55 item 2: guard waivers live in scripts/leakage_waivers.txt (kind<TAB>path<TAB>reason) ----------
    GUARD = "services/ledger/src/test/java/com/secondline/ledger/load/GuardTest.java"

    def waivers(self, *rows: str) -> None:
        write(self.root, "scripts/leakage_waivers.txt", "# header comment\n\n" + "".join(r + "\n" for r in rows))

    def test_KG_05_waiver_file_waives_one_exact_path_and_rule(self) -> None:
        write(self.root, self.GUARD, 'assertRejects("root_cause"); assertRejects("SLCANARY-");\n')
        self.waivers(f"truth-field\t{self.GUARD}\tasserts the loader rejects a root_cause key",
                     f"canary\t{self.GUARD}\tasserts the loader rejects the canary prefix")
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"waived truth-field {self.GUARD}", r.stdout)
        other = self.GUARD.replace("GuardTest", "OtherTest")
        write(self.root, other, 'String c = "root_cause";\n')  # exact path: a sibling is still a finding
        self.fails("truth-field", other)

    def test_KG_05_waiver_kind_is_per_rule(self) -> None:
        write(self.root, self.GUARD, 'assertRejects("root_cause"); assertRejects("SLCANARY-");\n')
        self.waivers(f"truth-field\t{self.GUARD}\tasserts the loader rejects a root_cause key")
        self.fails("canary", self.GUARD)  # only truth-field was waived

    def test_KG_05_waiver_never_covers_a_collected_canary(self) -> None:
        # a guard may name the prefix, never carry a real scenario canary
        write(self.root, self.GUARD, f'assertRejects("{CANARY}");\n')
        self.waivers(f"canary\t{self.GUARD}\tasserts the loader rejects the canary prefix")
        self.fails("canary", self.GUARD)

    def test_KG_05_bad_waiver_files_fail_closed(self) -> None:
        write(self.root, self.GUARD, 'String c = "root_cause";\n')
        bad = {
            "glob": f"truth-field\tservices/ledger/src/test/java/*.java\tglobs are never allowed here",
            "missing path": "truth-field\tservices/ledger/Nope.java\tthis file does not exist at all",
            "two columns": f"truth-field\t{self.GUARD}",
            "unknown kind": f"truth-fields\t{self.GUARD}\ttypo in the kind must not pass",
            "empty reason": f"truth-field\t{self.GUARD}\t ",
            "duplicate": f"truth-field\t{self.GUARD}\tfirst row\ntruth-field\t{self.GUARD}\tsecond row",
        }
        for name, row in bad.items():
            with self.subTest(name):
                self.waivers(row)
                r = run(self.root)
                self.assertEqual(r.returncode, 2, f"{name}: {r.stdout}{r.stderr}")
                self.assertIn("leakage_waivers.txt", r.stderr)

    def test_KG_05_prereg_is_a_design_document(self) -> None:
        # the prereg defines the grader's truth inputs; like docs/ it is never in an agent image
        write(self.root, "experiments/prereg/preregistration.md", "labels come from `truth.schema.json`\n")
        self.assertEqual(run(self.root).returncode, 0)
        write(self.root, "experiments/runs/r1/notes.md", "root_cause: B1\n")  # runs stay scanned
        self.fails("truth-field", "experiments/runs/r1/notes.md")


if __name__ == "__main__":
    unittest.main()
