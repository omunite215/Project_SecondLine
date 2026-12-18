"""OM-26 kit hardening (§11 §19 §21; guard tests cover REQ-006 / T-DOM-03): hpc.sh remote input.
Stdlib only, like the kit: python3 -m unittest discover -s tests/security"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))


def run_hpc(cmd: str, env_extra: dict, job_id: str | None) -> tuple[subprocess.CompletedProcess, bool]:
    """Runs scripts/hpc.sh with a stub ssh; returns (result, whether ssh was invoked)."""
    with tempfile.TemporaryDirectory() as d:
        stub, state, marker = Path(d, "bin"), Path(d, "state"), Path(d, "ssh-called")
        stub.mkdir()
        state.mkdir()
        (stub / "ssh").write_text(f'#!/bin/sh\necho "$@" > "{marker}"\n')
        (stub / "ssh").chmod(0o755)
        if job_id is not None:
            (state / "job_id").write_text(job_id + "\n")
        env = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}", "SL_HPC_STATE": str(state), **env_extra}
        r = subprocess.run(["bash", str(ROOT / "scripts/hpc.sh"), cmd], env=env, capture_output=True, text=True)
        return r, marker.exists()


class HpcRemoteInput(unittest.TestCase):
    def test_OM_26_hpc_logs_accepts_numeric_tail(self):
        r, called = run_hpc("logs", {"TAIL": "20"}, "12345")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(called)

    def test_OM_26_hpc_logs_rejects_non_numeric_tail(self):
        r, called = run_hpc("logs", {"TAIL": "1; scancel -u $USER"}, "12345")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(called, "ssh must not run with an unvalidated TAIL")

    def test_OM_26_hpc_rejects_non_numeric_job_id(self):
        for cmd in ("status", "logs", "down"):
            r, called = run_hpc(cmd, {}, "1; rm -rf ~")
            self.assertNotEqual(r.returncode, 0, cmd)
            self.assertFalse(called, f"{cmd}: ssh must not run with a tampered job id")

    def test_OM_26_hpc_rejects_non_numeric_port(self):
        r, called = run_hpc("down", {"SL_HPC_PORT": ".*"}, "12345")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(called, "a regex port would let pkill match unrelated ssh processes")




if __name__ == "__main__":
    unittest.main()
