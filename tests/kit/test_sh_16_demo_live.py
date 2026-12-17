"""SH-16 (§17 T-UI-02): scripts/demo_live.py, the live demo steps. Stack-free parts only: the tamper really changes a
signed field (so a passing tampered verify would be a real finding), the manifest lookup ignores older runs, and the
make target dispatches every step."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import demo_live  # noqa: E402


class DemoLive(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())

    def test_SH_16_committed_chain_is_the_fallback_and_is_complete(self):
        c = demo_live.committed_chain()
        for f in (c.file, c.keys, c.checkpoints, c.anchors):
            self.assertTrue(f.exists(), f)
        self.assertGreaterEqual(sum(1 for _ in c.file.open()), 2)  # a middle receipt to tamper with
        self.assertRegex(c.run_id, r"^[0-9a-f-]{36}$")
        self.assertIn("KG-12", c.label)

    def test_SH_16_tamper_changes_exactly_one_signed_field_of_the_middle_receipt(self):
        src = self.tmp / "r.jsonl"
        recs = [{"seq": i, "decision": "DENY", "reason_code": f"R{i}", "receipt_hash": f"h{i}"} for i in range(1, 6)]
        src.write_text("".join(json.dumps(r) + "\n" for r in recs))
        Path(str(src) + ".checkpoints.json").write_text("[]")
        dst = self.tmp / "t.jsonl"
        what = demo_live._tamper(src, dst)
        out = [json.loads(x) for x in dst.read_text().splitlines()]
        diffs = [(i, k) for i, (a, b) in enumerate(zip(recs, out)) for k in a if a[k] != b[k]]
        self.assertEqual(diffs, [(2, "reason_code")], what)
        self.assertTrue(Path(str(dst) + ".checkpoints.json").exists())  # verify needs the checkpoints beside it

    def test_SH_16_refused_export_is_explained_not_shown_raw(self):
        # A graded agent run's namespace is retired (ADR-019 Addendum A), so the export answers 403: the demo must say
        # why in plain words and fall back, not print the raw refusal as if the platform had failed.
        unit = self.tmp / "unit"
        unit.mkdir()
        refused = subprocess.CompletedProcess([], 2, "", "export_receipts: GET /admin/... -> 403 PERMISSION_DENIED\n")
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest import mock
        buf = StringIO()
        with mock.patch.object(demo_live, "make", return_value=refused) as m, redirect_stdout(buf):
            c = demo_live.live_chain({"unit_dir": str(unit), "ns": "n", "run_id": "r"})
        self.assertIsNone(c)
        self.assertTrue(m.call_args.kwargs.get("capture"), "export output must be captured, not streamed")
        out = buf.getvalue()
        self.assertNotIn("PERMISSION_DENIED", out)
        self.assertIn("retired after grading", out)

    def test_SH_16_newest_manifest_ignores_runs_before_the_step(self):
        runs = self.tmp / "runs"
        old = runs / "one" / "cmp_one_old" / "shards" / "1of1" / "units" / "u" / "manifest.json"
        new = runs / "one" / "cmp_one_new" / "shards" / "1of1" / "units" / "u" / "manifest.json"
        for p in (old, new):
            p.parent.mkdir(parents=True)
            p.write_text("{}")
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        orig = demo_live.RUNS
        demo_live.RUNS = runs
        try:
            self.assertEqual(demo_live.newest_manifest(time.time() - 60), new)
            self.assertIsNone(demo_live.newest_manifest(time.time() + 60))
        finally:
            demo_live.RUNS = orig

    def test_SH_16_make_target_dispatches_each_step(self):
        e = dict(os.environ, ENV_FILE=str(ROOT / ".env.example"))
        for step in ("agent", "verify", "fault", "replay", "all"):
            r = subprocess.run(["make", "-n", "--no-print-directory", "demo-live", f"STEP={step}"],
                               capture_output=True, text=True, cwd=ROOT, env=e)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"scripts/demo_live.py {step}", r.stdout)


if __name__ == "__main__":
    unittest.main()
