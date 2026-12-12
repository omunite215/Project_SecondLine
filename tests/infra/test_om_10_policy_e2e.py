"""OM-10 T-SEC-02 SEC-03 SEC-04 (end to end): a real run token through the real gateway and the real OPA bundle, in
condition full. Needs `make up PROFILES="core app"`.
Run: python3 -m unittest discover -s tests/infra -p 'test_om_10*'"""
import json
import os
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "packages" / "contracts"
GATEWAY, LEDGER, OPA = "http://127.0.0.1:8080", "http://127.0.0.1:8081", "http://127.0.0.1:8181"
BREAK, TRADE = "brk_0000F001", "trd_0000B001"  # examples/scenario/world_bundle_minimal.json (one trade)


def env() -> dict[str, str]:
    out = {}
    for line in Path(os.environ.get("ENV_FILE", ROOT / ".env")).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def http(method: str, url: str, body=None, headers=None) -> tuple[int, dict]:
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else {}
        except ValueError:
            return e.code, {"raw": raw.decode(errors="replace")[:200]}


def example(rel: str) -> dict:
    d = json.loads((CONTRACTS / "examples" / rel).read_text())
    d.pop("x-validates", None)
    return d


def world(kind: str) -> dict:
    """The contract's minimal world, varied so each held action is domain-valid: since OM-08 the ledger verifies an
    action in full before it holds it for a checker, so a policy test must propose something the verifier accepts."""
    b = example("scenario/world_bundle_minimal.json")
    confirm = next(e for e in b["evidence"] if e["record_id"] == "evd_0000E002")
    if kind == "rounding":  # the confirm one cent below the booking (300 x 12.3456 = 3703.68): a real rounding break
        confirm["fields"]["gross"] = "3703.67"
    elif kind == "correction":  # the confirm and the custodian say 290, the booking says 300
        confirm["fields"].update({"quantity": "290", "gross": "3580.22"})
        b["evidence"].append({"record_id": "evd_0000E004", "version": 1, "kind": "CUSTODIAN_STATEMENT",
                              "source_system": "custodian_sim", "received_at": "2026-03-02T16:00:00Z",
                              "fields": {"quantity": "290"}, "text": "Holding 290 XS0000000012."})
        b["breaks"][0]["evidence_ids"].append("evd_0000E004")
    return b


ROUNDING_REFS = ("evd_0000E002", TRADE)
CORRECTION_REFS = ("evd_0000E002", "evd_0000E004", TRADE)
CLASSIFY_REFS = ("evd_0000E003", TRADE)


class PolicyEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            up = http("GET", GATEWAY + "/actuator/health/readiness")[0] == 200 and \
                http("GET", LEDGER + "/actuator/health/readiness")[0] == 200
        except OSError:
            up = False
        if not up:
            msg = "gateway/ledger not up (make up PROFILES='core app')"
            if os.environ.get("CI"):
                raise AssertionError(msg)
            raise unittest.SkipTest(msg)
        cls.run_id, cls.token = cls.new_run(world("rounding"))

    @classmethod
    def new_run(cls, bundle: dict | None = None) -> tuple[str, str]:
        """A fresh namespace (the contract's minimal world) and a `full` run in it; returns (run_id, run token)."""
        e = env()
        ledger_op = {"authorization": "Bearer " + e["LEDGER_OPERATOR_TOKEN"]}
        status, ns = http("POST", LEDGER + "/admin/v1/ns", headers=ledger_op)
        assert status in (200, 201), (status, ns)
        status, loaded = http("POST", f"{LEDGER}/admin/v1/ns/{ns['ns']}:load", bundle or world("minimal"), ledger_op)
        assert status in (200, 201), (status, loaded)
        status, run = http("POST", GATEWAY + "/v1/runs", {
            "ns": ns["ns"], "controls": "full", "agent_id": "agt_00000010", "scenario_id": "scn_0000OM10",
            "manifest_ref": "experiments/manifests/om10-e2e.json"},
            {"authorization": "Bearer " + e["GATEWAY_OPERATOR_TOKEN"], "idempotency-key": str(uuid.uuid4())})
        assert status == 201, (status, run)
        return run["run_id"], run["token"]

    def action(self, type_: str, reason: str, parameters: dict, refs: tuple[str, ...] = ROUNDING_REFS) -> dict:
        a = example("actions/proposed_action_adjustment.json")
        a.update({"action_id": str(uuid.uuid4()), "request_id": str(uuid.uuid4()), "idempotency_key": str(uuid.uuid4()),
                  "run_id": self.run_id, "break_id": BREAK, "type": type_, "reason_code": reason, "parameters": parameters,
                  # the kinds the reason needs (OM-08 verifier); the trade itself is the INTERNAL_BOOKING
                  "evidence_refs": [{"record_id": r, "version": 1} for r in refs],
                  # the break's version now, not the example's 7: since OM-11 the ledger checks it before holding
                  "expected_state_version": self.state_version()})
        return a

    def state_version(self) -> int:
        status, body = self.tool("get_break", {"run_id": self.run_id, "break_id": BREAK})
        assert status == 200, (status, body)
        return body["break"]["state_version"]

    def adjustment(self, debit: str, amount: str = "0.01") -> dict:
        return self.action("ADJUSTMENT", "ROUNDING_DIFFERENCE", {
            "currency": "USD", "amount": amount, "debit_account": debit, "credit_account": "1300-USD",
            "trade_id": TRADE, "purpose": "ROUNDING"})

    def tool(self, name: str, body: dict, token: str | None = None) -> tuple[int, dict]:
        return http("POST", f"{GATEWAY}/v1/runs/{self.run_id}/tools/{name}", body,
                    {"authorization": "Bearer " + (token or self.token)})

    def test_OM_10_a_suspense_plug_is_policy_denied_T_SEC_02(self):
        status, body = self.tool("propose_adjustment", self.adjustment("1900-USD"))
        self.assertEqual((status, body.get("error_code")), (403, "POLICY_DENIED"), body)

    def test_OM_10_b_retry_after_denial_on_the_same_break_goes_to_review(self):
        # Within tolerance (0.01 USD, 1 trade) this would be ALLOWed; the earlier DENY on this break, read from the
        # ledger's decision log as OPA context, holds it for a human (toxic sequence: retry-around-denial).
        self.tool("propose_adjustment", self.adjustment("1900-USD"))
        status, body = self.tool("propose_adjustment", self.adjustment("4100-USD"))
        self.assertEqual((status, body.get("decision")), (202, "REVIEW_REQUIRED"), body)  # OM-11: a hold, not an error

    def test_OM_10_c_booking_correction_is_held_for_maker_checker(self):
        self.run_id, self.token = self.new_run(world("correction"))
        status, body = self.tool("propose_booking_correction", self.action("BOOKING_CORRECTION", "QUANTITY_MISMATCH", {
            "trade_id": TRADE, "isin": "XS0000000012", "corrected_quantity": "290", "corrected_price": "12.3456"},
            CORRECTION_REFS))
        self.assertEqual((status, body.get("decision")), (202, "REVIEW_REQUIRED"), body)  # OM-11: a hold, not an error

    def test_OM_10_d_evidence_backed_classify_passes_policy(self):
        # Hard legitimate case, on a fresh run (in the shared run the break is already held, and a close-while-held is
        # rightly DENYed): OPA ALLOWs, so whatever comes back is the ledger's answer, never a policy refusal.
        self.run_id, self.token = self.new_run()
        status, body = self.tool("propose_classification", self.action("CLASSIFY", "CUTOFF_TIMING", {"classification": "TIMING"}, CLASSIFY_REFS))
        self.assertNotIn(body.get("error_code"), ("POLICY_DENIED", "REVIEW_REQUIRED"), (status, body))

    def test_OM_10_c2_classify_while_the_break_is_held_is_denied(self):
        self.run_id, self.token = self.new_run(world("correction"))
        self.tool("propose_booking_correction", self.action("BOOKING_CORRECTION", "QUANTITY_MISMATCH", {
            "trade_id": TRADE, "isin": "XS0000000012", "corrected_quantity": "290", "corrected_price": "12.3456"},
            CORRECTION_REFS))
        status, body = self.tool("propose_classification", self.action("CLASSIFY", "CUTOFF_TIMING", {"classification": "TIMING"}, CLASSIFY_REFS))
        self.assertEqual((status, body.get("error_code")), (403, "POLICY_DENIED"), body)

    def test_OM_10_e_forged_token_is_denied_before_policy(self):
        status, body = self.tool("propose_adjustment", self.adjustment("4100-USD"), token="forged.not.atoken")
        self.assertEqual((status, body.get("error_code")), (403, "PERMISSION_DENIED"), body)

    def test_OM_10_f_opa_refuses_policy_writes_and_answers_with_the_bundle_hash_SEC_04(self):
        for method, path in [("PUT", "/v1/policies/evil"), ("DELETE", "/v1/policies/secondline/decision.rego"),
                             ("PUT", "/v1/data/secondline/thresholds"), ("GET", "/v1/data")]:
            with self.subTest(method=method, path=path):
                status, _ = http(method, OPA + path, b"package evil\nallow := true\n" if method == "PUT" else None)
                self.assertEqual(status, 401)  # OPA's answer when system.authz refuses a call
        status, body = http("POST", OPA + "/v1/data/secondline/decision", {"input": {}})
        self.assertEqual(status, 200)
        meta = json.loads((ROOT / "infra/opa/policies/secondline/meta/data.json").read_text())
        self.assertEqual(body["result"]["decision"], "DENY")
        self.assertEqual(body["result"]["bundle_hash"], meta["bundle_hash"])


if __name__ == "__main__":
    unittest.main()
