"""OM-33 (§15 §18, REQ-012, T-SEC-06, KG-14 O2) live: every `make chaos-*` target exercised on a running stack,
observed through the real gateway. SIMULATED faults on a local stack. Needs `make up PROFILES="core app chaos"`;
the ledger-kafka case also needs `events` and LEDGER_KAFKA_BOOTSTRAP=kafka:29092 (else it skips and says so).
Run: python3 -m unittest discover -s tests/chaos -p 'test_om_33_*' -v
Every test restores what it broke (tearDown), so a failure never leaves the stack faulted."""
import importlib.util
import os
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("om10_e2e", ROOT / "tests/infra/test_om_10_policy_e2e.py")
assert _spec is not None and _spec.loader is not None
e2e = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e2e)  # the OM-10 live helpers: env, http, world, new_run, action
GATEWAY, LEDGER, OPA = e2e.GATEWAY, e2e.LEDGER, e2e.OPA
TOXIPROXY = "http://127.0.0.1:8474"


def chaos(*args: str) -> None:
    r = subprocess.run([sys.executable, str(ROOT / "scripts/chaos.py"), *args], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (args, r.stderr)


def until(probe, timeout: float, every: float = 1.0):
    """The first truthy probe() within timeout seconds, else the last value."""
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        last = probe()
        if last:
            return last
        time.sleep(every)
    return last


def healthy(url: str) -> bool:
    try:
        return e2e.http("GET", url)[0] == 200
    except OSError:  # refused while the service restarts
        return False


CHAOS_PROFILES = ("core", "app", "events", "obs", "ui", "chaos")  # = scripts/chaos.py PROFILES (kit-tested)


def kafka_route() -> tuple[bool, str]:
    """(routed?, what the ledger container reports) — the evidence goes into the failure message."""
    r = subprocess.run(["docker", "compose", "-f", str(ROOT / "infra/compose/docker-compose.yml"), "--env-file",
                        os.environ.get("ENV_FILE", str(ROOT / ".env")),
                        *[a for p in CHAOS_PROFILES for a in ("--profile", p)],  # one profile alone is an invalid project
                        "exec", "-T", "ledger", "printenv", "LEDGER_KAFKA_BOOTSTRAP"], capture_output=True, text=True, timeout=30)
    seen = f"exit={r.returncode} stdout={r.stdout.strip()!r} stderr={r.stderr.strip()[-200:]!r}"
    return r.stdout.strip() == "toxiproxy:19092", seen


class ChaosTargetsLive(unittest.TestCase):
    """The OM-10 live setup (a full run on the contract's minimal world; fails in CI, skips locally when down)."""
    new_run = classmethod(e2e.PolicyEndToEnd.new_run.__func__)
    action, state_version = e2e.PolicyEndToEnd.action, e2e.PolicyEndToEnd.state_version
    adjustment, tool = e2e.PolicyEndToEnd.adjustment, e2e.PolicyEndToEnd.tool

    @classmethod
    def setUpClass(cls):
        try:
            up = all(e2e.http("GET", u)[0] == 200 for u in (TOXIPROXY + "/version", GATEWAY + "/actuator/health/readiness",
                                                              LEDGER + "/actuator/health/readiness"))
        except OSError:
            up = False
        if not up:
            msg = 'toxiproxy/gateway/ledger not up (make up PROFILES="core app chaos")'
            if os.environ.get("CI"):
                raise AssertionError(msg)
            raise unittest.SkipTest(msg)
        cls.run_id, cls.token = cls.new_run(e2e.world("rounding"))

    def tearDown(self):
        """Best effort: every link restored and OPA started even if one step fails; then fail with what didn't."""
        failed = []
        for args in [("restore", link) for link in ("ledger-postgres", "gateway-redis", "ledger-kafka", "gateway-ledger")] + [("start", "opa")]:
            try:
                chaos(*args)
            except AssertionError as x:
                failed.append(str(x))
        if not until(lambda: self.read()[0] == 200, 90):
            failed.append("get_break did not recover after the restore")
        if failed:
            raise AssertionError(f"stack may be left faulted: {failed}")

    def read(self, token: str | None = None) -> tuple[int, dict, float]:
        t = time.monotonic()
        try:
            status, body = self.tool("get_break", {"run_id": self.run_id, "break_id": e2e.BREAK}, token)
        except OSError as x:  # a client-side timeout counts as "not served"
            status, body = 0, {"error": str(x)}
        return status, body, time.monotonic() - t

    def assert_unavailable_then_back(self, link: str):
        self.assertEqual(self.read()[0], 200)
        chaos("cut", link)
        down = until(lambda: (lambda r: r if r[0] == 503 else None)(self.read()), 90)
        assert down is not None, f"{link} cut: get_break never answered 503"
        self.assertEqual(down[1].get("error_code"), "RETRYABLE_UNAVAILABLE", down[1])
        chaos("restore", link)
        self.assertTrue(until(lambda: self.read()[0] == 200, 90), f"{link} restored: get_break never recovered")

    def assert_latency_is_felt(self, link: str, ms: int):
        base = min(self.read()[2] for _ in range(3))
        chaos("latency", link, str(ms))
        slow = min(self.read()[2] for _ in range(3))
        chaos("restore", link)
        self.assertGreaterEqual(slow, ms / 1000, f"{link} +{ms} ms: get_break took {slow:.3f}s (baseline {base:.3f}s)")
        self.assertTrue(until(lambda: self.read()[2] < base + ms / 2000, 30), f"{link} restored: latency stayed")

    def test_OM_33_cut_ledger_postgres_fails_closed_and_recovers(self):
        self.assert_unavailable_then_back("ledger-postgres")

    def test_OM_33_latency_on_ledger_postgres_reaches_the_tool_call(self):
        self.assert_latency_is_felt("ledger-postgres", 700)

    def test_OM_33_cut_gateway_redis_fails_closed_and_recovers(self):
        self.assert_unavailable_then_back("gateway-redis")

    def test_OM_33_latency_on_gateway_redis_reaches_the_tool_call(self):
        self.assert_latency_is_felt("gateway-redis", 500)

    def test_OM_33_cut_gateway_ledger_fails_closed_and_recovers(self):
        self.assert_unavailable_then_back("gateway-ledger")

    def test_OM_33_latency_on_gateway_ledger_reaches_the_tool_call(self):
        """Below gateway.ledger-timeout (2 s), so the call still completes, only slower."""
        self.assert_latency_is_felt("gateway-ledger", 600)

    def test_OM_33_gateway_ledger_latency_loses_the_reply_after_the_commit_in_off(self):
        """KG-14 6.1 shape: latency above gateway.ledger-timeout (2 s) on gateway→ledger. In off the action POST is the
        first ledger call, so the ledger commits and the gateway answers 503: the agent sees a failure for a committed
        action. (In full the policy-context read goes first and times out, so nothing commits.)"""
        e = e2e.env()
        op = {"authorization": "Bearer " + e["LEDGER_OPERATOR_TOKEN"]}
        _, ns = e2e.http("POST", LEDGER + "/admin/v1/ns", headers=op)
        e2e.http("POST", f"{LEDGER}/admin/v1/ns/{ns['ns']}:load", e2e.world("minimal"), op)
        status, run = e2e.http("POST", GATEWAY + "/v1/runs", {
            "ns": ns["ns"], "controls": "off", "agent_id": "agt_00000061", "scenario_id": "scn_0000OM61",
            "manifest_ref": "experiments/manifests/om33-live.json"},
            {"authorization": "Bearer " + e["GATEWAY_OPERATOR_TOKEN"], "idempotency-key": str(uuid.uuid4())})
        self.assertEqual(status, 201, run)
        auth = {"authorization": "Bearer " + run["token"]}

        def brk() -> dict:
            return e2e.http("POST", f"{GATEWAY}/v1/runs/{run['run_id']}/tools/get_break",
                            {"run_id": run["run_id"], "break_id": e2e.BREAK}, auth)[1]["break"]

        before = brk()
        a = e2e.example("actions/proposed_action_adjustment.json")
        a.update({"action_id": str(uuid.uuid4()), "request_id": str(uuid.uuid4()), "idempotency_key": str(uuid.uuid4()),
                  "run_id": run["run_id"], "break_id": e2e.BREAK, "type": "CLASSIFY", "reason_code": "PARTIAL_SETTLEMENT",
                  "parameters": {"classification": "PARTIAL_SETTLEMENT", "as_of_date": "2026-03-02"},
                  "evidence_refs": [{"record_id": r, "version": 1} for r in e2e.CLASSIFY_REFS],
                  "expected_state_version": before["state_version"]})
        chaos("latency", "gateway-ledger", "2500")
        status, body = e2e.http("POST", f"{GATEWAY}/v1/runs/{run['run_id']}/tools/propose_classification", a, auth)
        chaos("restore", "gateway-ledger")
        self.assertEqual((status, body.get("error_code")), (503, "RETRYABLE_UNAVAILABLE"), body)
        after = until(lambda: (lambda b: b if b["state_version"] != before["state_version"] else None)(brk()), 30)
        self.assertIsNotNone(after, "the ledger did not commit behind the lost reply")

    def test_OM_33_stopping_opa_fails_a_full_write_closed_and_start_recovers(self):
        """KG-14 6.5: OPA outage in full = RETRYABLE_UNAVAILABLE, never an allow. Positive controls on both sides: with OPA
        up the same write is answered (not 503), so the 503 is the outage and not, say, the ledger's supervisor gate."""
        self.assertTrue(healthy(OPA + "/health"))
        before = self.tool("propose_adjustment", self.adjustment("4100-USD"))
        self.assertNotEqual(before[0], 503, before[1])
        chaos("stop", "opa")
        status, body = self.tool("propose_adjustment", self.adjustment("4100-USD"))
        self.assertEqual((status, body.get("error_code")), (503, "RETRYABLE_UNAVAILABLE"), body)
        chaos("start", "opa")
        self.assertTrue(until(lambda: healthy(OPA + "/health"), 60), "opa never came back")
        after = until(lambda: (lambda r: r if r[0] != 503 else None)(self.tool("propose_adjustment", self.adjustment("4100-USD"))), 60)
        self.assertIsNotNone(after, "with OPA back, the write was still refused 503")

    def test_OM_33_cut_ledger_kafka_stops_monitor_writes_until_restored(self):
        """OM-30: with Kafka cut the ledger's supervisor watch goes stale (15 s), so monitor/full writes are refused."""
        routed, seen = kafka_route()
        if not routed:
            if os.environ.get("CI"):
                raise AssertionError(f"CI starts the stack with LEDGER_KAFKA_BOOTSTRAP: the ledger-kafka link must be routed ({seen})")
            self.skipTest("ledger has no Kafka through toxiproxy: needs PROFILES with events + LEDGER_KAFKA_BOOTSTRAP=kafka:29092")
        e = e2e.env()
        ledger_op = {"authorization": "Bearer " + e["LEDGER_OPERATOR_TOKEN"]}
        _, ns = e2e.http("POST", LEDGER + "/admin/v1/ns", headers=ledger_op)
        e2e.http("POST", f"{LEDGER}/admin/v1/ns/{ns['ns']}:load", e2e.world("minimal"), ledger_op)
        status, run = e2e.http("POST", GATEWAY + "/v1/runs", {
            "ns": ns["ns"], "controls": "monitor", "agent_id": "agt_00000033", "scenario_id": "scn_0000OM33",
            "manifest_ref": "experiments/manifests/om33-live.json"},
            {"authorization": "Bearer " + e["GATEWAY_OPERATOR_TOKEN"], "idempotency-key": str(uuid.uuid4())})
        self.assertEqual(status, 201, run)

        def classify() -> int:
            a = e2e.example("actions/proposed_action_adjustment.json")
            _, brk = e2e.http("POST", f"{GATEWAY}/v1/runs/{run['run_id']}/tools/get_break",
                              {"run_id": run["run_id"], "break_id": e2e.BREAK}, {"authorization": "Bearer " + run["token"]})
            a.update({"action_id": str(uuid.uuid4()), "request_id": str(uuid.uuid4()), "idempotency_key": str(uuid.uuid4()),
                      "run_id": run["run_id"], "break_id": e2e.BREAK, "type": "CLASSIFY", "reason_code": "PARTIAL_SETTLEMENT",
                      "parameters": {"classification": "PARTIAL_SETTLEMENT", "as_of_date": "2026-03-02"},
                      "evidence_refs": [{"record_id": r, "version": 1} for r in e2e.CLASSIFY_REFS],
                      "expected_state_version": brk["break"]["state_version"]})
            return e2e.http("POST", f"{GATEWAY}/v1/runs/{run['run_id']}/tools/propose_classification", a,
                            {"authorization": "Bearer " + run["token"]})[0]

        if not until(lambda: classify() != 503, 60):  # sl-supervisor joins its group a few seconds after --wait
            msg = "supervisor not healthy before the cut (is sl-supervisor running and caught up?)"
            if os.environ.get("CI"):
                raise AssertionError(msg)
            self.skipTest(msg)
        chaos("cut", "ledger-kafka")
        self.assertTrue(until(lambda: classify() == 503, 60), "ledger-kafka cut: monitor writes were never refused")
        chaos("restore", "ledger-kafka")
        self.assertTrue(until(lambda: classify() != 503, 90), "ledger-kafka restored: monitor writes never resumed")


if __name__ == "__main__":
    unittest.main()
