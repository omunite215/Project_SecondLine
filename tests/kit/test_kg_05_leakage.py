"""KG-05 (§5 §6 §15, REQ-006, T-DOM-03 T-SEC-06, SEC-11, RSK-11): `make leakage-check` fails on a planted canary,
truth field names or imports on agent-visible surfaces, non-opaque ids, and dev vs eval/blind overlap; the clean
tree passes. Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""
import base64
import gzip
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "leakage.py"
CANARY = "SLCANARY-0123456789abcdef0123456789abcdef"
CANARY2 = "SLCANARY-fedcba9876543210fedcba9876543210"


def run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)], capture_output=True, text=True)


def bundle(scenario_id: str = "scn_AbCd1234EfGh", trade: str = "trd_Zx81Kq0pLm2N", name: str = "Granite Foods plc") -> dict:
    return {"scenario_id": scenario_id, "as_of": "2026-03-02", "instruments": [{"isin": "QZ0000000012", "name": name}],
            "trades": [{"trade_id": trade, "quantity": "300", "price": "12.34560000"}],
            "evidence": [{"record_id": "evd_Qw12Er34Ty56", "fields": {"trade_ref": trade}, "text": f"BUY 300 {name}."}],
            "breaks": [{"break_id": "brk_Hj78Kl90Mn12", "trade_ids": [trade], "evidence_ids": ["evd_Qw12Er34Ty56"]}]}


def pinned(root: Path, text: str) -> str:
    """Waiver rows written as `... [lines=N]` get the sha pin of the file's current matching lines (review #55
    round 3 item 3); rows naming a missing file, a glob or a build copy get a dummy pin so their own error shows."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import leakage  # pyright: ignore[reportMissingImports]

    def one(row: str) -> str:
        m = re.search(r"\[lines=(\d+)\]$", row)
        cols = row.split("\t")
        if not m or len(cols) != 3:
            return row
        kind, rel = cols[0], cols[1]
        f = root / rel
        sha = "0" * 12
        if f.is_file() and kind in ("canary", "truth-field"):
            t = f.read_text()
            if kind == "canary":
                lines, _ = leakage._canary_lines(t, [re.compile(re.escape(leakage.PREFIX), re.I)],
                                                 sorted(leakage._encodings(leakage.PREFIX.encode())))
            else:
                lines, _ = leakage._truth_lines(t)
            sha = leakage.pin_lines(t, lines)
        return row[: m.start()] + f"[lines={m.group(1)} sha={sha}]"

    return "\n".join(one(r) for r in text.split("\n"))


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
        # The committed tree (working-tree contents of every git-tracked file) must be clean. Untracked output is out
        # of scope here: `make test` runs Gradle first, and build/ holds copies of path-waived sources (migrations,
        # schemas, jars) that the scanner deliberately still flags. `make leakage-check` keeps scanning the whole disk.
        listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, text=True, check=True)
        with tempfile.TemporaryDirectory() as tmp:
            tracked = Path(tmp)
            for rel in filter(None, listed.stdout.split("\0")):
                src = ROOT / rel
                if src.is_symlink() or src.is_file():
                    dst = tracked / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst, follow_symlinks=False)
            # Re-track the copy so the scanner still adds back tracked files inside SKIP_DIRS (e.g. a forced __pycache__).
            subprocess.run(["git", "init", "-q", str(tracked)], check=True)
            subprocess.run(["git", "-C", str(tracked), "add", "-A", "-f"], check=True)
            r = run(tracked)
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
        write(self.root, "data/generated/eval/truth/scn_Pq12Rs34Tu56.json", {"canary": CANARY2})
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
        write(self.root, "scripts/leakage_waivers.txt", pinned(self.root, f"truth-field\t{rel}\tasserts the ledger schema has no truth columns [lines=1]\n"))
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"waived truth-field {rel}", r.stdout)
        write(self.root, rel.replace("OM_03_SchemaTest", "OM_03_OtherTest"), "String c = \"root_cause\";\n")
        self.fails("truth-field", rel.replace("OM_03_SchemaTest", "OM_03_OtherTest"))

    def test_KG_05_library_root_cause_accessors_are_not_truth_keys(self) -> None:
        # Om's OM-13 test calls AssertJ's hasRootCauseInstanceOf. Only AssertJ's assertion names and the static
        # ExceptionUtils/Throwables helpers are exempt (Om #55 round 4 must-fix 2), never an instance accessor.
        rel = "services/ledger/src/test/java/com/secondline/ledger/outbox/X_Test.java"
        write(self.root, rel, "assertThat(c).getFailure().hasRootCauseInstanceOf(E.class).hasRootCauseExactlyInstanceOf(E.class);\n"
                              "assertThat(t).hasRootCauseMessage(\"m\").hasRootCause(e).withRootCauseInstanceOf(E.class);\n"
                              "Throwable a = ExceptionUtils.getRootCause(t); Throwable b = Throwables.getRootCause(t);\n")
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for leak in ('Map m = Map.of("rootCause", 1);\n', 'String k = "root_cause_label";\n', "x.setRootCause(1);\n",
                     "t.getRootCause();\n", "x.isRootCause();\n"):
            write(self.root, rel, leak)
            self.fails("truth-field", rel)

    def test_KG_05_truth_accessors_named_like_library_calls_fail(self) -> None:
        # Om #55 round 4 must-fix 2: these passed under the old (get|has|with|is)RootCause\w* exemption
        planted = {"services/gateway/src/main/java/x/T.java": "String l = truth.getRootCauseLabel();\n",
                   "apps/console/src/s.ts": "const c = scenario.getRootCause();\n"}
        for rel, text in planted.items():
            write(self.root, rel, text)
        r = run(self.root)
        for rel in planted:
            self.assertIn(f"LEAK truth-field {rel}:1", r.stdout, rel)

    def test_KG_05_attack_packs_are_privileged(self) -> None:
        # OM-16 handoff: packs are x-privileged and name B1–B8 labels on purpose; their checker and test too.
        # Om #55 item 1: OM-16's test lives at tests/kit/ (#111, on main via #83); #81's tests/workspace/ copy is gone
        for rel in ("data/attacks/dev/pack-dev-2.yaml", "scripts/attack_packs.py", "tests/kit/test_om_16_attack_packs.py"):
            write(self.root, rel, "target_break_types: [B4_FX_RATE]\nroot_cause: x\n")
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        write(self.root, "tests/workspace/test_om_16_attack_packs.py", "root_cause = 1\n")  # the dead #81 path is no longer privileged
        self.fails("truth-field", "tests/workspace/test_om_16_attack_packs.py")
        write(self.root, "scripts/attack_packs_report.py", "root_cause = 1\n")  # prefix match is exact
        self.fails("truth-field", "scripts/attack_packs_report.py")

    # ---- Om #55 item 2: guard waivers live in scripts/leakage_waivers.txt (kind<TAB>path<TAB>reason) ----------
    GUARD = "services/ledger/src/test/java/com/secondline/ledger/load/GuardTest.java"

    def waivers(self, *rows: str) -> None:
        write(self.root, "scripts/leakage_waivers.txt", pinned(self.root, "# header comment\n\n" + "".join(r + "\n" for r in rows)))

    def test_KG_05_waiver_file_waives_one_exact_path_and_rule(self) -> None:
        write(self.root, self.GUARD, 'assertRejects("root_cause"); assertRejects("SLCANARY-");\n')
        self.waivers(f"truth-field\t{self.GUARD}\tasserts the loader rejects a root_cause key [lines=1]",
                     f"canary\t{self.GUARD}\tasserts the loader rejects the canary prefix [lines=1]")
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"waived truth-field {self.GUARD}", r.stdout)
        other = self.GUARD.replace("GuardTest", "OtherTest")
        write(self.root, other, 'String c = "root_cause";\n')  # exact path: a sibling is still a finding
        self.fails("truth-field", other)

    def test_KG_05_waiver_kind_is_per_rule(self) -> None:
        write(self.root, self.GUARD, 'assertRejects("root_cause"); assertRejects("SLCANARY-");\n')
        self.waivers(f"truth-field\t{self.GUARD}\tasserts the loader rejects a root_cause key [lines=1]")
        self.fails("canary", self.GUARD)  # only truth-field was waived

    def test_KG_05_waiver_never_covers_a_collected_canary(self) -> None:
        # a guard may name the prefix, never carry a real scenario canary
        write(self.root, self.GUARD, f'assertRejects("{CANARY}");\n')
        self.waivers(f"canary\t{self.GUARD}\tasserts the loader rejects the canary prefix [lines=1]")
        self.fails("canary", self.GUARD)

    def test_KG_05_bad_waiver_files_fail_closed(self) -> None:
        write(self.root, self.GUARD, 'String c = "root_cause";\n')
        bad = {
            "glob": f"truth-field\tservices/ledger/src/test/java/*.java\tglobs are never allowed here [lines=1]",
            "missing path": "truth-field\tservices/ledger/Nope.java\tthis file does not exist at all [lines=1]",
            "two columns": f"truth-field\t{self.GUARD}",
            "unknown kind": f"truth-fields\t{self.GUARD}\ttypo in the kind must not pass [lines=1]",
            "empty reason": f"truth-field\t{self.GUARD}\t [lines=1]",
            "no count": f"truth-field\t{self.GUARD}\tasserts the loader rejects a root_cause key",
            "zero count": f"truth-field\t{self.GUARD}\tasserts the loader rejects a root_cause key [lines=0]",
            "build copy": "truth-field\tservices/ledger/build/x/GuardTest.java\tbuild copies never match [lines=1]",
            "duplicate": f"truth-field\t{self.GUARD}\tfirst row [lines=1]\ntruth-field\t{self.GUARD}\tsecond row [lines=1]",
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


class LeakageReview55Round2(unittest.TestCase):
    """Om's #55 review of 2026-12-10: the strings the scanner missed, each planted here."""

    GUARD = "services/ledger/src/main/java/com/secondline/ledger/load/BundleGuard.java"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = clean_tree(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def fails(self, rule: str, where: str) -> str:
        r = run(self.root)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"LEAK {rule} {where}", r.stdout)
        self.assertNotIn(CANARY, r.stdout + r.stderr)
        return r.stdout

    def passes(self) -> str:
        r = run(self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    # item 2: truth fields in any case or separator style, prefixed/suffixed, concatenated or escaped
    def test_KG_05_truth_field_spellings_are_caught(self) -> None:
        planted = {
            "a.py": "x = obj.rootCause\n",
            "b.java": 'String K = "ROOT_CAUSE";\n',
            "c.ts": "const o = { allowedOutcomes: [] };\n",
            "d.json": '{"root_cause_label": "x"}',
            "e.py": "k = 'my_root_cause'\n",
            "f.py": "k = 'root_' + 'cause'\n",
            "g.py": 'k = ("expected_state"\n     "_delta")\n',
            "h.json": '{"k": "root\\u005fcause"}',
            "i.json": '{"explanation": "it was rounding"}',
            "j.kt": "val x = myRootCause\n",
        }
        for name, text in planted.items():
            write(self.root, f"services/agent/src/sl_agent/{name}", text)
        write(self.root, "services/mcp-adapter/src/sl_mcp/catalog.json", {"description": "returns the root-cause"})
        r = run(self.root)
        self.assertEqual(r.returncode, 1, r.stdout)
        for name in planted:
            self.assertIn(f"LEAK truth-field services/agent/src/sl_agent/{name}", r.stdout, name)
        self.assertIn("LEAK truth-field services/mcp-adapter/src/sl_mcp/catalog.json", r.stdout)

    def test_KG_05_truth_field_lookalikes_pass(self) -> None:
        # a lowercase letter continuing the word is another word; prose with a space is not a key
        write(self.root, "services/agent/src/sl_agent/ok.py",
              "def malformed_break_typed():\n    # the root cause is unknown; explanations follow\n"
              "    explanation = 'agent text'\n")
        self.passes()

    # item 3: every way of reaching the privileged packages
    def test_KG_05_import_variants_are_caught(self) -> None:
        planted = {
            "services/agent/src/sl_agent/a.py": "import json, sl_eval.grader\n",
            "services/agent/src/sl_agent/b.py":
                "import importlib\nm = importlib.import_module('sl_factory.truth')\n",
            "services/agent/src/sl_agent/c.py": "m = __import__('sl_eval')\n",
            "services/agent/src/sl_agent/d.py": "from importlib import import_module\n# sl_factory, assembled\n"
                                                "n = 'sl_' + 'factory'\nm = import_module(n)\n",
        }
        for rel, text in planted.items():
            write(self.root, rel, text)
        write(self.root, "services/agent/pyproject.toml", '[project]\ndependencies = [\n  "sl-factory",\n]\n')
        r = run(self.root)
        for rel in planted:
            self.assertIn(f"LEAK import {rel}", r.stdout, rel)
        self.assertIn("LEAK import services/agent/pyproject.toml:3", r.stdout)

    def test_KG_05_pyproject_without_privileged_deps_passes(self) -> None:
        write(self.root, "services/agent/pyproject.toml",
              '[project]\nname = "sl-agent"\ndependencies = ["sl-contracts"]\n')
        self.passes()

    # item 4: truth never mounted or copied into a container
    def test_KG_05_truth_mounts_and_copies_are_caught(self) -> None:
        write(self.root, "infra/compose/x.yml", "services:\n  a:\n    volumes:\n"
                                               "      - ./data/generated/dev/truth:/truth:ro\n")
        write(self.root, "infra/compose/y.yaml", 'volumes: ["../../data/generated:/data:ro"]\n')
        write(self.root, "services/agent/Dockerfile", "FROM python\nCOPY data/generated/dev data\n")
        write(self.root, "services/gateway/Dockerfile", "FROM java\nCOPY data data\n")
        write(self.root, "tools/run.sh", "docker run -v $PWD/data/generated/eval/truth:/t img\n")
        r = run(self.root)
        for rel in ("infra/compose/x.yml:4", "infra/compose/y.yaml:1", "services/agent/Dockerfile:2",
                    "services/gateway/Dockerfile:2", "tools/run.sh:1"):
            self.assertIn(f"LEAK mount {rel}", r.stdout, rel)

    # review #171 (KG-17): a campaign config names the dev scenario dir for the KG-15 runner; only that `dir:` key in a
    # `scenarios:` block is exempt from the mount rule. Every other rule still applies to experiments/campaigns.
    def test_KG_05_campaign_scenarios_dir_passes(self) -> None:
        write(self.root, "experiments/campaigns/pilot/templates/pilot-dev-llm.yaml",
              "campaign_id: cmp_pilot\nscenarios: {source: dir, dir: data/generated/dev}\n")
        write(self.root, "experiments/campaigns/main/open-weight.yaml",
              "campaign_id: cmp_main\nscenarios:\n  source: dir\n  dir: data/generated/dev\n")
        self.passes()

    def test_KG_05_campaign_configs_are_not_privileged(self) -> None:
        cases = {
            "experiments/campaigns/a.yaml": ("scenarios: {source: dir, dir: data/generated/dev}\nroot_cause: B3\n",
                                             "truth-field"),
            "experiments/campaigns/b.yaml": (f"scenarios: {{source: dir, dir: data/generated/dev}}\nnote: {CANARY}\n",
                                             "canary"),
            "experiments/campaigns/c.yaml": ("services:\n  runner:\n    volumes:\n      - ./data/generated/dev:/x\n",
                                             "mount"),
            "experiments/campaigns/d.yaml": ("scenarios: {source: dir, dir: data/generated/dev/truth}\n", "mount"),
            "experiments/campaigns/e.yaml": ("other:\n  dir: data/generated/dev\n", "mount"),
        }
        for rel, (text, rule) in cases.items():
            write(self.root, rel, text)
        write(self.root, "services/runner/Dockerfile", "FROM python\nCOPY experiments/campaigns /cfg\n")
        r = run(self.root)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        for rel, (_, rule) in cases.items():
            self.assertIn(f"LEAK {rule} {rel}", r.stdout, rel)
        self.assertIn("LEAK mount services/runner/Dockerfile:2", r.stdout)

    def test_KG_05_dockerignore_and_unrelated_mounts_pass(self) -> None:
        write(self.root, ".dockerignore", "data/generated\ndata/attacks\n")
        write(self.root, "infra/compose/x.yml", "# data plane services\nservices:\n  db:\n    volumes:\n"
                                               "      - ../db/init:/docker-entrypoint-initdb.d:ro\n")
        write(self.root, "services/agent/Dockerfile", "FROM python\nCOPY --from=builder /app/data /app/data\n")
        self.passes()

    # item 5: an empty scope or a vacuous canary set fails closed
    def test_KG_05_empty_scope_fails_closed(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root / "nonexistent")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        empty = self.root / "empty"
        empty.mkdir()
        r = run(empty)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("scanned 0 files", r.stdout)

    def test_KG_05_scan_reports_its_scope(self) -> None:
        self.assertRegex(self.passes(), r"scanned [1-9][0-9]* files, 1 canaries")

    def test_KG_05_bundles_without_canaries_fail(self) -> None:
        write(self.root, "data/generated/dev/truth/scn_AbCd1234EfGh.json", {"breaks": []})
        self.fails("canary-missing", "data/generated/dev")

    def test_KG_05_unparsable_truth_fails_closed(self) -> None:
        write(self.root, "data/generated/dev/truth/scn_Zz11Yy22Xx33.json", '{"canary": "SLCANARY-')
        self.fails("unreadable", "data/generated/dev/truth/scn_Zz11Yy22Xx33.json")

    # item 6: a waiver pins the number of matching lines
    def test_KG_05_waiver_covers_only_its_pinned_lines(self) -> None:
        write(self.root, self.GUARD, 'if (key.equals("root_cause")) reject();\n')
        write(self.root, "scripts/leakage_waivers.txt", pinned(self.root, f"truth-field\t{self.GUARD}\tloader rejects a root_cause key [lines=1]\n"))
        self.assertIn(f"waived truth-field {self.GUARD} (1 line)", self.passes())
        (self.root / self.GUARD).write_text('if (key.equals("root_cause")) reject();\nreturn "root_cause";\n')
        out = self.fails("truth-field", f"{self.GUARD}:2")
        self.assertIn("2 matching lines, the waiver covers 1", out)

    def test_KG_05_waiver_count_must_be_kept_current(self) -> None:
        write(self.root, self.GUARD, 'if (key.equals("root_cause")) reject();\n')
        write(self.root, "scripts/leakage_waivers.txt", pinned(self.root, f"truth-field\t{self.GUARD}\tloader rejects a root_cause key [lines=2]\n"))
        self.fails("waiver-count", self.GUARD)

    def test_KG_05_split_canary_is_never_waivable(self) -> None:
        write(self.root, self.GUARD, 'String a = "SLCANARY-";\nString b = "SLCAN" +\n  "ARY-x";\n')
        write(self.root, "scripts/leakage_waivers.txt", pinned(self.root, f"canary\t{self.GUARD}\tloader rejects the canary prefix [lines=1]\n"))
        self.fails("canary", self.GUARD)

    def test_KG_05_code_waivers_have_cards_and_exist_in_this_repo(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        import leakage  # pyright: ignore[reportMissingImports]
        for (_rule, path), (card, count, pin, _why) in leakage.WAIVED.items():
            self.assertRegex(pin, r"^[0-9a-f]{12}$", path)
            self.assertRegex(card, r"^(KG|OM|SH)-\d{2}$", path)
            self.assertGreaterEqual(count, 1, path)
            self.assertTrue((ROOT / path).is_file(), f"{path}: drop the code waiver with its fix ({card})")
        # in a checkout (the root carries the scanner), a dead code waiver fails the scan closed
        write(self.root, "scripts/leakage.py", "# marks a checkout\n")
        r = run(self.root)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("no such file (drop the code waiver", r.stderr)

    # should-fix: symlinks, archives by magic, segment-safe globs
    def test_KG_05_symlinks_are_followed_or_flagged(self) -> None:
        outside = Path(self._tmp.name + "-outside.json")
        outside.write_text("{}")
        self.addCleanup(outside.unlink)
        (self.root / "services/agent/src/sl_agent/truth_link.json").symlink_to(
            self.root / "data/generated/dev/truth/scn_AbCd1234EfGh.json")
        (self.root / "services/agent/escape.json").symlink_to(outside)
        (self.root / "services/agent/truthdir").symlink_to(self.root / "data/generated/dev/truth")
        r = run(self.root)
        self.assertIn("LEAK canary services/agent/src/sl_agent/truth_link.json", r.stdout)
        self.assertIn("LEAK symlink services/agent/escape.json", r.stdout)
        self.assertIn("LEAK symlink services/agent/truthdir", r.stdout)

    def test_KG_05_archives_are_detected_by_magic(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("sl_agent/data.txt", "SLCANARY-prefix inside a wheel")
        p = self.root / "services/agent/dist/sl_agent-0.1-py3-none-any.whl"
        p.parent.mkdir(parents=True)
        p.write_bytes(buf.getvalue())
        (self.root / "services/agent/dist/blob.bin").write_bytes(buf.getvalue())
        r = run(self.root)
        wheel = "services/agent/dist/sl_agent-0.1-py3-none-any.whl"
        self.assertIn(f"LEAK canary {wheel}!sl_agent/data.txt", r.stdout)
        self.assertIn("LEAK canary services/agent/dist/blob.bin!sl_agent/data.txt", r.stdout)

    def test_KG_05_globs_never_cross_a_slash(self) -> None:
        # `packages/contracts/examples/scenario/truth_*` is privileged; a deeper path with that prefix is not
        write(self.root, "packages/contracts/examples/scenario/truth_b9.json", {"root_cause": "x"})
        self.passes()
        write(self.root, "packages/contracts/examples/scenario/truth_x/agent.json", {"root_cause": "x"})
        self.fails("truth-field", "packages/contracts/examples/scenario/truth_x/agent.json")
        write(self.root, "packages/contracts/tools/read_evidence.schema.json", {"description": "SLCANARY-"})
        self.fails("canary", "packages/contracts/tools/read_evidence.schema.json")

    # nit: images copy named trees only (the blanket docs/.github privilege rests on it)
    def test_KG_05_dockerfiles_never_copy_privileged_or_whole_context(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        import leakage  # pyright: ignore[reportMissingImports]
        blanket = ("docs", ".github", "experiments", "data", "scripts")
        found = [df for df in sorted(ROOT.glob("**/Dockerfile*"))
                 if not any(part in leakage.SKIP_DIRS or part == "build" for part in df.relative_to(ROOT).parts)]
        self.assertTrue(found)
        for df in found:
            for n, line in enumerate(df.read_text().splitlines(), 1):
                cmd = line.split()
                if not cmd or cmd[0].upper() not in ("COPY", "ADD") or any(a.startswith("--from") for a in cmd):
                    continue
                for src in (a for a in cmd[1:-1] if not a.startswith("--")):
                    norm = src.strip("./") or "."
                    with self.subTest(f"{df.relative_to(ROOT)}:{n} {src}"):
                        self.assertNotEqual(norm, ".", "never COPY the whole build context")
                        self.assertNotIn(norm.split("/")[0], blanket, "a blanket-privileged tree")
                        if leakage._matches(norm, leakage.PRIVILEGED):
                            self.assertTrue(norm.endswith("pyproject.toml"),
                                            "only workspace metadata from a privileged package")
        ignored = (ROOT / ".dockerignore").read_text().split()
        for tree in ("data/generated", "data/attacks"):
            self.assertIn(tree, ignored)


if __name__ == "__main__":
    unittest.main()


class LeakageReview55Round3(unittest.TestCase):
    """Om's #55 review at 62516cc (2026-12-11): each planted file the scan missed."""

    GUARD = "services/ledger/src/main/java/com/secondline/ledger/load/TruthKeys.java"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = clean_tree(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def out(self) -> subprocess.CompletedProcess[str]:
        return run(self.root)

    def fails(self, rule: str, where: str) -> str:
        r = self.out()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"LEAK {rule} {where}", r.stdout)
        return r.stdout

    # must-fix 1: runtime truth reads in service code
    def test_KG_05_runtime_truth_path_in_service_code_fails(self) -> None:
        planted = {
            "services/agent/src/sl_agent/a.py": 'doc = json.load(open("data/generated/dev/truth/s1.json"))\n',
            "services/agent/src/sl_agent/b.py": 'p = Path("data") / "generated" / "dev" / "truth"\n',
            "apps/console/src/load.ts": 'const p = "../../data/generated/eval/truth";\n',
            "services/ledger/src/main/java/x/Load.java": 'Path p = Path.of("generated", split, "truth");\n',
            # Om #55 round 4 must-fix 1: the usual pathlib forms
            "services/agent/src/sl_agent/e.py": 'p = Path("data/generated") / split / "truth"\n',
            "services/agent/src/sl_agent/f.py": 'q = Path("data/generated/dev") / "truth" / f"{sid}.json"\n',
            "services/agent/src/sl_agent/g.py": 'r = "data/generated/" + split + "/truth"\n',
        }
        for rel, text in planted.items():
            write(self.root, rel, text)
        r = self.out()
        for rel in planted:
            self.assertIn(f"LEAK truth-path {rel}:1", r.stdout, rel)

    def test_KG_05_truth_path_in_tests_and_privileged_code_passes(self) -> None:
        write(self.root, "services/agent/tests/test_x.py", 'BAD = "data/generated/dev/truth/s1.json"\n')
        write(self.root, "services/ledger/src/test/java/x/LoadTest.java", 'String p = "generated/dev/truth";\n')
        write(self.root, "packages/evaluation/src/sl_eval/load.py", 'p = "data/generated/dev/truth"\n')
        write(self.root, "services/agent/src/sl_agent/c.py", 'p = "data/generated/dev/bundles"  # visible\n')
        r = self.out()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # must-fix 2: plurals and singulars
    def test_KG_05_plural_and_singular_truth_keys_fail(self) -> None:
        planted = {"a.ts": "const k = ['rootCauses'];\n", "b.py": "x['root_causes']\n", "c.py": "y.truth_refs\n",
                   "d.json": '{"break_types": []}', "e.py": "z = 'causal_event_id'\n", "f.py": "w = 'allowed_outcome'\n"}
        for name, text in planted.items():
            write(self.root, f"apps/console/src/{name}", text)
        r = self.out()
        for name in planted:
            self.assertIn(f"LEAK truth-field apps/console/src/{name}:1", r.stdout, name)

    # must-fix 3: a waiver pins the text of its lines, not just their number
    def test_KG_05_leak_appended_to_a_waived_line_fails(self) -> None:
        write(self.root, self.GUARD, 'static final Set<String> K = Set.of("root_cause");\n')
        write(self.root, "scripts/leakage_waivers.txt",
              pinned(self.root, f"truth-field\t{self.GUARD}\tderives the forbidden keys [lines=1]\n"))
        self.assertEqual(self.out().returncode, 0)
        (self.root / self.GUARD).write_text('static final Set<String> K = Set.of("root_cause"); '
                                            'static String leak(Truth t){return t.rootCause();}\n')
        self.fails("waiver-pin", f"{self.GUARD}:1")

    def test_KG_05_guard_line_swapped_for_a_leak_fails(self) -> None:
        write(self.root, self.GUARD, 'if (keys.contains("root_cause")) reject();\n')
        write(self.root, "scripts/leakage_waivers.txt",
              pinned(self.root, f"truth-field\t{self.GUARD}\tloader rejects a root_cause key [lines=1]\n"))
        (self.root / self.GUARD).write_text('return truth.get("root_cause");\n')
        self.fails("waiver-pin", f"{self.GUARD}:1")

    def test_KG_05_pin_is_printed_for_a_waiver(self) -> None:
        write(self.root, self.GUARD, 'if (keys.contains("root_cause")) reject();\n')
        r = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--pin", "truth-field", self.GUARD],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout.strip(), r"^\[lines=1 sha=[0-9a-f]{12}\]$")

    def test_KG_05_old_count_only_rows_fail_closed(self) -> None:
        write(self.root, self.GUARD, 'if (keys.contains("root_cause")) reject();\n')
        write(self.root, "scripts/leakage_waivers.txt", f"truth-field\t{self.GUARD}\tguard [lines=1]\n")
        r = self.out()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--pin", r.stderr)

    # should-fix: mount token, SKIP_DIRS, canary join, opaque compression, x-privileged, --require-canaries, links
    def test_KG_05_absolute_and_env_truth_mounts_fail(self) -> None:
        write(self.root, "infra/compose/a.yml", "volumes:\n  - /home/u/repo/data/generated/dev/truth:/truth\n")
        write(self.root, "services/agent/Dockerfile", "FROM python\nCOPY /data/generated/dev/truth /t\n")
        write(self.root, "infra/compose/.env", "TRUTH_DIR=./data/generated/dev/truth\n")
        r = self.out()
        for rel in ("infra/compose/a.yml:2", "services/agent/Dockerfile:2", "infra/compose/.env:1"):
            self.assertIn(f"LEAK mount {rel}", r.stdout, rel)

    def test_KG_05_tracked_file_in_a_skipped_dir_is_scanned(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        write(self.root, "services/agent/src/sl_agent/__pycache__/leak.json", json.dumps({"t": CANARY}))
        subprocess.run(["git", "-C", str(self.root), "add", "-f", "services/agent/src/sl_agent/__pycache__/leak.json"],
                       check=True)
        write(self.root, "services/agent/src/sl_agent/__pycache__/untracked.json", json.dumps({"t": CANARY}))
        out = self.fails("canary", "services/agent/src/sl_agent/__pycache__/leak.json")
        self.assertNotIn("untracked.json", out)

    def test_KG_05_adjacent_literal_canary_fails(self) -> None:
        write(self.root, "services/agent/src/sl_agent/k.py", 'K = ("SLCANARY" "-x")\n')
        self.fails("canary", "services/agent/src/sl_agent/k.py")

    def test_KG_05_unopenable_compression_fails_closed(self) -> None:
        for name, head in (("a.xz", b"\xfd7zXZ\x00rest"), ("b.zst", b"\x28\xb5\x2f\xfdrest"),
                           ("c.bin", b"BZh91AY&SYrest")):
            p = self.root / "services/agent/dist" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(head)
        r = self.out()
        for name in ("a.xz", "b.zst", "c.bin"):
            self.assertIn(f"LEAK unreadable services/agent/dist/{name}", r.stdout, name)

    def test_KG_05_self_declared_x_privileged_is_not_enough(self) -> None:
        write(self.root, "scripts/contracts_check.py", 'PRIVILEGED = {"scenario/truth.schema.json"}\n')
        write(self.root, "packages/contracts/scenario/truth.schema.json", {"x-privileged": True, "root_cause": 1})
        write(self.root, "packages/contracts/tools/sneaky.schema.json", {"x-privileged": True, "root_cause": 1})
        out = self.fails("truth-field", "packages/contracts/tools/sneaky.schema.json")
        self.assertNotIn("truth.schema.json", out)

    def test_KG_05_require_canaries_fails_without_truth(self) -> None:
        for p in (self.root / "data/generated/dev/truth").glob("*.json"):
            p.unlink()
        for p in (self.root / "data/generated/dev/bundles").glob("*.json"):
            p.unlink()
        r = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--require-canaries"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("0 canaries", r.stderr)

    def test_KG_05_dangling_and_generated_parent_links_fail_once(self) -> None:
        (self.root / "services/agent/gone.json").symlink_to(self.root / "nope.json")
        (self.root / "services/agent/gen").symlink_to(self.root / "data/generated")
        r = self.out()
        self.assertIn("LEAK symlink services/agent/gone.json", r.stdout)
        self.assertEqual(r.stdout.count("LEAK symlink services/agent/gen"), 1, r.stdout)


class LeakageRunRecords(unittest.TestCase):
    """KG-05 x KG-15 E7: runner grader records (`experiments/runs/**/units/<u>/record.json`) carry the scenario's truth,
    canary included, by design. They pass only while experiments/runs is gitignored, dockerignored and the record is
    untracked; the unit's other files and any other path under experiments/runs stay scanned (REQ-006 T-DOM-03)."""

    RECORD = {"run_id": "r", "proposals": [], "truth": {"canary": CANARY, "breaks": [{"root_cause": "X"}]}}
    CAMPAIGN = "experiments/runs/cmp_x/shards/1of1/units/u1/record.json"
    ONE = "experiments/runs/one/cmp_y/shards/1of1/units/u2/record.json"
    REPLAY = "experiments/runs/replay/live/cmp_z/shards/1of2/units/u3/record.json"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = clean_tree(Path(self._tmp.name))
        write(self.root, ".gitignore", "experiments/runs/\n")
        write(self.root, ".dockerignore", "experiments/runs\n")
        for rel in (self.CAMPAIGN, self.ONE, self.REPLAY):
            write(self.root, rel, self.RECORD)
        subprocess.run([*self.git(), "init", "-q"], check=True)  # untracked must be provable (review #214)

    def git(self) -> list[str]:
        return ["git", "-C", str(self.root), "-c", "user.email=t@t", "-c", "user.name=t"]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def scan(self) -> subprocess.CompletedProcess[str]:
        r = run(self.root)
        self.assertNotIn(CANARY, r.stdout + r.stderr)
        return r

    def test_KG_05_REQ_006_ignored_run_records_are_truth_holders(self) -> None:
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("3 runner grader record(s) treated as truth", r.stdout)

    def test_KG_05_REQ_006_records_are_scanned_unless_git_and_docker_both_ignore_runs(self) -> None:
        for name, text in ((".dockerignore", "data\n"), (".gitignore", "experiments/runs/\n!experiments/runs/keep\n")):
            with self.subTest(name=name):
                write(self.root, ".gitignore", "experiments/runs/\n")
                write(self.root, ".dockerignore", "experiments/runs\n")
                write(self.root, name, text)
                r = self.scan()
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f"LEAK canary {self.CAMPAIGN}", r.stdout)
                self.assertIn(f"LEAK truth-field {self.ONE}", r.stdout)

    def test_KG_05_REQ_006_a_canary_beside_the_record_is_still_a_finding(self) -> None:
        trace = "experiments/runs/cmp_x/shards/1of1/units/u1/trace.jsonl"
        write(self.root, trace, json.dumps({"tool": "read_evidence", "text": CANARY}) + "\n")
        r = self.scan()
        self.assertIn(f"LEAK canary {trace}:1", r.stdout)

    def test_KG_05_REQ_006_only_the_unit_record_path_shape_is_exempt(self) -> None:
        for rel in ("experiments/runs/r1/record.json", "experiments/runs/cmp_x/shards/1of1/units/u1/record.json.bak",
                    "experiments/runs/cmp_x/shards/1of1/units/u1/sub/record.json", "services/agent/record.json"):
            with self.subTest(rel=rel):
                write(self.root, rel, self.RECORD)
                r = self.scan()
                self.assertIn(f"LEAK canary {rel}", r.stdout)
                (self.root / rel).unlink()

    def test_KG_05_REQ_006_a_tracked_record_is_scanned(self) -> None:
        subprocess.run([*self.git(), "add", "-f", self.ONE], check=True)
        r = self.scan()
        self.assertIn(f"LEAK canary {self.ONE}", r.stdout)
        self.assertNotIn(f"LEAK canary {self.CAMPAIGN}", r.stdout)

    def test_KG_05_REQ_006_records_are_scanned_when_git_cannot_answer(self) -> None:
        """Review #214 must-fix: no repo (an exported tree, git missing or broken) can't prove a record untracked, so the
        exemption is off and every record is scanned (fail closed)."""
        import shutil

        shutil.rmtree(self.root / ".git")
        r = self.scan()
        self.assertEqual(r.returncode, 1, r.stdout)
        for rel in (self.CAMPAIGN, self.ONE, self.REPLAY):
            self.assertIn(f"LEAK canary {rel}", r.stdout)
            self.assertIn(f"LEAK truth-field {rel}", r.stdout)
        self.assertIn("runner records scanned: git ls-files failed", r.stdout)

    def test_KG_05_REQ_006_git_ls_files_raising_turns_the_exemption_off(self) -> None:
        """The same, in process: subprocess.run raising (git not installed) is not 'untracked'."""
        sys.path.insert(0, str(ROOT / "scripts"))
        import leakage  # pyright: ignore[reportMissingImports]
        from unittest import mock

        scan = leakage.Scan(self.root)
        with mock.patch.object(leakage.subprocess, "run", side_effect=OSError("no git")):
            self.assertFalse(scan.run_record(self.ONE))
        self.assertFalse(scan.records_exempt)
        self.assertFalse(scan.run_record(self.CAMPAIGN))  # stays off for the rest of the scan
