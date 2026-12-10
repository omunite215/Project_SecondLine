"""OM-06 SEC-01 ADR-013: the MCP adapter container has no route to Postgres, Redis, OPA or the ledger; it reaches only
the gateway. Needs `make up PROFILES="core app"`.
Run: python3 -m unittest discover -s tests/infra -p 'test_om_06*'"""
import json
import os
import subprocess
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "-f", str(ROOT / "infra/compose/docker-compose.yml"),
           "--env-file", os.environ.get("ENV_FILE", str(ROOT / ".env"))]
PROBE = ("import socket,sys\n"
         "try:\n"
         "    socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=3).close(); print('OPEN')\n"
         "except OSError as e:\n"
         "    print('BLOCKED', type(e).__name__)\n")


def probe(host: str, port: int) -> str:
    r = subprocess.run(COMPOSE + ["exec", "-T", "mcp-adapter", "python", "-c", PROBE, host, str(port)],
                       capture_output=True, text=True, timeout=30)
    return (r.stdout + r.stderr).strip()


class McpAdapterNetwork(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = probe("127.0.0.1", 8000)
        if "OPEN" not in out:
            msg = f"mcp-adapter not up (make up PROFILES='core app'): {out[:200]}"
            if os.environ.get("CI"):
                raise AssertionError(msg)  # CI must never skip the boundary check
            raise unittest.SkipTest(msg)

    def test_OM_06_adapter_cannot_reach_backend_SEC_01(self):
        for host, port in [("postgres", 5432), ("redis", 6379), ("opa", 8181), ("ledger", 8081)]:
            with self.subTest(host=host):
                self.assertIn("BLOCKED", probe(host, port))

    def test_OM_06_adapter_reaches_gateway(self):
        self.assertIn("OPEN", probe("gateway", 8080))

    def test_OM_06_adapter_serves_health_and_mcp_on_loopback(self):
        with urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=5) as r:
            self.assertEqual(json.load(r), {"status": "ok"})
        req = urllib.request.Request(
            "http://127.0.0.1:8000/mcp",
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode(),
            headers={"content-type": "application/json", "accept": "application/json, text/event-stream",
                     "mcp-protocol-version": "2025-06-18"})
        with urllib.request.urlopen(req, timeout=10) as r:
            tools = json.load(r)["result"]["tools"]
        self.assertEqual(len(tools), 19)

    def test_OM_06_real_gateway_denies_a_forged_token_T_SEC_02(self):
        """Through the adapter to the real gateway: a forged bearer comes back as the gateway's typed denial.
        Skips (with reason) while main's gateway has no tool route yet (OM-05, PR #39)."""
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "list_breaks",
                           "arguments": {"run_id": "3f2e1d0c-4b5a-4968-8776-655443322110", "status": "OPEN"}}}
        req = urllib.request.Request(
            "http://127.0.0.1:8000/mcp", data=json.dumps(call).encode(),
            headers={"content-type": "application/json", "accept": "application/json, text/event-stream",
                     "mcp-protocol-version": "2025-06-18", "authorization": "Bearer forged.not-a-run-token.x"})
        with urllib.request.urlopen(req, timeout=15) as r:
            result = json.load(r)["result"]
        code = result["structuredContent"]["error_code"]
        if code == "RETRYABLE_UNAVAILABLE":
            raise unittest.SkipTest("gateway has no /v1/runs/{runId}/tools route on this branch yet (OM-05, PR #39)")
        self.assertTrue(result["isError"])
        self.assertEqual(code, "PERMISSION_DENIED")


if __name__ == "__main__":
    unittest.main()
