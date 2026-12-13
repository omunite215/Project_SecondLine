"""KG-11 S8 (Om #167 O4, ADR-014 Addendum D): the sl-supervisor service runs under the `events` compose profile, as
consumer group `sl-supervisor`, mounts its key as a read-only file (never an inline secret) and has a healthcheck.
Stdlib only: python3 -m unittest discover -s tests/kit"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = (ROOT / "infra/compose/docker-compose.yml").read_text(encoding="utf-8")


def service_block(name: str) -> str:
    m = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|^  # ----|\Z)", COMPOSE, re.S | re.M)
    assert m is not None, f"no {name} service"
    return m.group(1)


class SupervisorService(unittest.TestCase):
    def test_KG_11_supervisor_service_is_under_the_events_profile(self):
        b = service_block("sl-supervisor")
        self.assertRegex(b, r"profiles:\s*\[events\]")
        self.assertRegex(b, r"dockerfile:\s*services/supervisor/Dockerfile")
        self.assertIn("healthcheck:", b)

    def test_KG_11_supervisor_consumes_ledger_events_as_group_sl_supervisor(self):
        src = (ROOT / "services/supervisor/src/sl_supervisor/kafka_adapter.py").read_text(encoding="utf-8")
        self.assertRegex(src, r'GROUP = "sl-supervisor"')
        self.assertRegex(src, r'TOPIC = "ledger\.events"')
        self.assertIn("SL_KAFKA_BOOTSTRAP: kafka:29092", service_block("sl-supervisor"))
        watch = ROOT / "services/ledger/src/main/java/com/secondline/ledger/supervisor/KafkaSupervisorWatch.java"
        self.assertIn('GROUP = "sl-supervisor"', watch.read_text(encoding="utf-8"))

    def test_KG_11_supervisor_key_is_a_read_only_bind_mount_not_an_inline_secret(self):
        b = service_block("sl-supervisor")
        self.assertRegex(b, r"source: \.\./\.\./secrets/supervisor-service\.jwk, target: [^,]+, read_only: true")
        self.assertNotRegex(b, r'"d"\s*:|BEGIN .*PRIVATE')

    def test_KG_11_supervisor_image_runs_the_service_entrypoint(self):
        df = (ROOT / "services/supervisor/Dockerfile").read_text(encoding="utf-8")
        self.assertIn('CMD ["python", "-m", "sl_supervisor"]', df)

    def test_KG_11_supervisor_runs_hardened_with_the_explicit_i9_label(self):
        b = service_block("sl-supervisor")
        self.assertIn("SL_SUPERVISOR_I9: not_evaluated", b)  # review #183 must-fix 3
        self.assertRegex(b, r"read_only: true\n")
        self.assertRegex(b, r"tmpfs: \[/tmp\]")
        self.assertRegex(b, r"cap_drop: \[ALL\]")
        self.assertIn('"no-new-privileges:true"', b)
        self.assertRegex(b, r'user: "\$\{SL_SUPERVISOR_UID:-10001\}"')


if __name__ == "__main__":
    unittest.main()
