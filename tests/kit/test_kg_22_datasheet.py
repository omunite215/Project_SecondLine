"""KG-22 (§6 §21, REQ-015, T-DOC-01, NFR-06): datasheet hashes match the manifests; the docs carry the §6 sections.
Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import datasheet  # noqa: E402  # pyright: ignore[reportMissingImports]

DATASHEET = ROOT / "docs/datasheets/second-line-scenarios.md"
GOVERNANCE = ROOT / "docs/data-governance.md"
CARD_TEMPLATE = ROOT / "docs/model-cards/TEMPLATE.md"

# §6 "Dataset documentation" fields, as datasheet headings.
SECTION_6 = (
    "Motivation", "Composition", "Generation algorithm", "Splits", "Source snapshots and hashes",
    "Rights and licensing", "Exclusion criteria", "Label adjudication", "Synthetic-only scope",
    "Known fidelity limitations", "Intended use and misuse cases",
)
# Mitchell et al. 2019 model-card sections.
MITCHELL = (
    "Model details", "Intended use", "Factors", "Metrics", "Evaluation data", "Training data",
    "Quantitative analyses", "Ethical considerations", "Caveats and recommendations",
)


def headings(p: Path) -> set[str]:
    return {ln.lstrip("#").strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.startswith("## ")}


class DatasheetInTempCopy(unittest.TestCase):
    """datasheet.py against a throwaway copy of the manifests + datasheet, never the real files."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for rel in datasheet.manifest_paths(ROOT) + [DATASHEET.relative_to(ROOT)]:
            (self.tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, self.tmp / rel)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_KG_22_datasheet_hashes_match_the_manifests(self):
        self.assertEqual(datasheet.check(ROOT), [], "run: python3 scripts/datasheet.py --write")

    def test_KG_22_an_edited_manifest_fails_the_check(self):
        m = self.tmp / "data/generated/dev/MANIFEST.json"
        doc = json.loads(m.read_text(encoding="utf-8"))
        doc["scenarios"][0]["snapshot_hash"] = "sha256:" + "0" * 64
        m.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        self.assertTrue(datasheet.check(self.tmp))

    def test_KG_22_a_missing_manifest_fails_the_check(self):
        (self.tmp / "data/generated/dev/MANIFEST.json").unlink()
        self.assertTrue(datasheet.check(self.tmp))

    def test_KG_22_a_hand_edited_table_fails_the_check(self):
        text = (self.tmp / DATASHEET.relative_to(ROOT)).read_text(encoding="utf-8")
        (self.tmp / DATASHEET.relative_to(ROOT)).write_text(text.replace("sha256:", "sha256:f", 1), encoding="utf-8")
        self.assertTrue(datasheet.check(self.tmp))

    def test_KG_22_missing_markers_fail_closed(self):
        (self.tmp / DATASHEET.relative_to(ROOT)).write_text("# no markers\n", encoding="utf-8")
        self.assertTrue(datasheet.check(self.tmp))

    def test_KG_22_write_then_check_is_clean(self):
        m = self.tmp / "data/generated/dev/MANIFEST.json"
        doc = json.loads(m.read_text(encoding="utf-8"))
        doc["count"] += 0
        doc["scenarios"] = doc["scenarios"][:3]
        m.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        datasheet.write(self.tmp)
        self.assertEqual(datasheet.check(self.tmp), [])

    def test_KG_22_cli_exits_1_on_a_stale_datasheet(self):
        (self.tmp / "data/generated/dev/MANIFEST.json").write_text('{"count": 0, "scenarios": []}\n', encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "scripts/datasheet.py"), "--root", str(self.tmp)],
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


class Scope(unittest.TestCase):
    def test_KG_22_never_reads_eval_or_blind(self):
        """Golden rule 5: held-out splits are deny-listed; their hashes enter the datasheet via the frozen prereg."""
        for rel in datasheet.manifest_paths(ROOT):
            parts = set(rel.parts)
            self.assertFalse(parts & {"eval", "blind", "truth"}, rel)

    def test_KG_22_datasheet_has_the_section_6_fields(self):
        self.assertEqual(set(SECTION_6) - headings(DATASHEET), set())

    def test_KG_22_model_card_template_has_the_mitchell_sections(self):
        self.assertEqual(set(MITCHELL) - headings(CARD_TEMPLATE), set())

    def test_KG_22_governance_covers_sources_scope_misuse_and_review(self):
        self.assertEqual({"Sources and licenses", "Hashes", "Synthetic-only scope", "Misuse cases",
                          "External review status"} - headings(GOVERNANCE), set())

    def test_KG_22_docs_make_no_certification_claims(self):
        for p in (DATASHEET, GOVERNANCE, CARD_TEMPLATE):
            low = p.read_text(encoding="utf-8").lower()
            for bad in ("certified", "bank-safe", "regulator-approved", "compliant with"):
                self.assertNotIn(bad, low, f"{p.name}: {bad}")


if __name__ == "__main__":
    unittest.main()
