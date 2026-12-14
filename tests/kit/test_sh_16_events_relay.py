"""SH-16 / OM-13 / OM-30 (§12 §17 REQ-008): `make up` with the events profile turns the outbox relay and the ledger's
supervisor watch on, so a default stack can run monitor/full and demo a halt.

`make bootstrap` keeps LEDGER_KAFKA_BOOTSTRAP empty in .env (test_om_01_bootstrap): without `events` there is no
broker, and the relay must stay off. With `events`, `make up` passes kafka:29092 unless the caller set a value.
KG-14 #207 found the gap: with the relay off every monitor/full run read supervisor_gap at baseline."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = ROOT / "infra/compose/docker-compose.yml"


def up_line(profiles: str) -> str:
    """The compose command `make up` would run (dry run against .env.example)."""
    e = dict(os.environ, ENV_FILE=str(ROOT / ".env.example"))
    r = subprocess.run(["make", "-n", "--no-print-directory", "up", f"PROFILES={profiles}"],
                       capture_output=True, text=True, cwd=ROOT, env=e)
    assert r.returncode == 0, r.stderr
    return next(line for line in r.stdout.splitlines() if " up -d " in line)


def kafka_for(profiles: str, caller: str | None = None) -> str | None:
    """LEDGER_KAFKA_BOOTSTRAP as the recipe's shell would export it to compose (None = not exported)."""
    line = up_line(profiles)
    if "LEDGER_KAFKA_BOOTSTRAP=" not in line:
        return None
    assign = re.search(r"LEDGER_KAFKA_BOOTSTRAP=(\S+)", line)
    assert assign, line
    env = {"PATH": os.environ["PATH"]} | ({"LEDGER_KAFKA_BOOTSTRAP": caller} if caller is not None else {})
    r = subprocess.run(["sh", "-c", f"printf %s {assign.group(1)}"], capture_output=True, text=True, env=env)
    return r.stdout


class EventsTurnsRelayOn(unittest.TestCase):
    def test_SH_16_up_with_events_exports_the_broker(self):
        self.assertEqual(kafka_for("core app events"), "kafka:29092")
        self.assertEqual(kafka_for("core app events chaos"), "kafka:29092")  # chaos.yml then routes it via the proxy

    def test_SH_16_up_without_events_leaves_the_relay_off(self):
        self.assertIsNone(kafka_for("core app"))  # .env's empty value stands: no broker, no relay
        self.assertIsNone(kafka_for("core app chaos"))

    def test_SH_16_a_caller_value_wins(self):
        self.assertEqual(kafka_for("core app events", caller="kafka:9999"), "kafka:9999")

    @unittest.skipUnless(shutil.which("docker") or os.environ.get("CI"), "docker not installed")
    def test_SH_16_the_exported_value_beats_the_empty_env_file(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            env = tmp / ".env"
            subprocess.run([sys.executable, str(ROOT / "scripts/bootstrap_env.py"), "--path", str(env)],
                           check=True, capture_output=True)
            cmd = ["docker", "compose", "-f", str(COMPOSE_FILE), "--env-file", str(env)]
            for p in ("core", "app", "events"):
                cmd += ["--profile", p]
            r = subprocess.run(cmd + ["config", "--format", "json"], capture_output=True, text=True, cwd=ROOT,
                               env=dict(os.environ, LEDGER_KAFKA_BOOTSTRAP="kafka:29092"))
            self.assertEqual(r.returncode, 0, r.stderr[:300])
            ledger = json.loads(r.stdout)["services"]["ledger"]["environment"]
            self.assertEqual(ledger["LEDGER_KAFKA_BOOTSTRAP"], "kafka:29092")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
