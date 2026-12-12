"""OM-15 §11 REQ-016 SEC-11 T-SEC-06: after a full run (real token, denied and held calls, a forged token), none of the
run token, the operator tokens or any bearer/JWT shape appears in the gateway, ledger or OPA logs.
Needs `make up PROFILES="core app"`. Run: python3 -m unittest discover -s tests/infra -p 'test_om_15*'"""
import base64
import os
import re
import subprocess
import unittest
from pathlib import Path

import test_om_10_policy_e2e as om10  # a module import, so discovery doesn't run the OM-10 tests twice

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "-f", str(ROOT / "infra/compose/docker-compose.yml"),
           "--env-file", os.environ.get("ENV_FILE", str(ROOT / ".env"))]
JWT = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
BEARER = re.compile(r"(?i)bearer\s+(?!\[REDACTED\])\S+")


class NoSecretsInLogs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        om10.PolicyEndToEnd.setUpClass()  # skips (or fails in CI) unless core+app is up; creates a full run
        cls.e2e = om10.PolicyEndToEnd()
        e = cls.e2e
        e.tool("propose_adjustment", e.adjustment("1900-USD"))  # DENY
        e.tool("propose_booking_correction", e.action("BOOKING_CORRECTION", "QUANTITY_MISMATCH", {
            "trade_id": "trd_0000B001", "isin": "XS0000000012", "corrected_quantity": "100", "corrected_price": "101.25"}))
        # A forged JWS built at runtime (the source holds nothing secret-shaped; the pre-commit scan flags literals).
        b64 = lambda raw: base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
        cls.forged = ".".join([b64('{"alg":"EdDSA"}'), b64('{"forged":1}'), b64("forged-signature")])
        e.tool("propose_adjustment", e.adjustment("4100-USD"), token=cls.forged)
        om10.http("GET", "http://127.0.0.1:8081/admin/v1/ns", headers={"authorization": "Bearer wrong-operator-token-value"})
        r = subprocess.run(COMPOSE + ["logs", "--no-color", "gateway", "ledger", "opa"], capture_output=True, text=True, timeout=60)
        cls.logs = r.stdout + r.stderr

    def test_OM_15_logs_were_collected(self):
        self.assertGreater(len(self.logs), 200)

    def test_OM_15_no_run_or_operator_token_in_logs(self):
        e = om10.env()
        for name, value in [("run token", self.e2e.token), ("LEDGER_OPERATOR_TOKEN", e["LEDGER_OPERATOR_TOKEN"]),
                            ("GATEWAY_OPERATOR_TOKEN", e["GATEWAY_OPERATOR_TOKEN"])]:
            with self.subTest(name=name):
                self.assertNotIn(value, self.logs)
                self.assertNotIn(value[:16], self.logs)  # not even a prefix

    def test_OM_15_no_bearer_or_jwt_shape_in_logs(self):
        self.assertEqual(BEARER.findall(self.logs), [])
        self.assertEqual(JWT.findall(self.logs), [])


if __name__ == "__main__":
    unittest.main()
