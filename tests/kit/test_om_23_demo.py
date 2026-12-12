"""OM-23 §17 T-UI-02 RSK-13 NFR-11 REQ-013: the demo environment. Three dev cases (approved correction, blocked suspense
plug, escalation) driven by a SCRIPTED proposer through the gateway; a deterministic reset; a labelled recorded-trace
playback that needs no network; credentials never printed or written; nothing depends on Explorer.

The driver is exercised end to end against an in-process stub of the ledger/gateway/review routes it calls. The live
proof is `make demo-up && make demo-test` (docs/demo/RUNBOOK.md)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "infra/demo/fixtures.json"
RECORDED = ROOT / "infra/demo/recorded/demo-trace.json"
MAKE = (ROOT / "Makefile").read_text()
TOKEN = f"eyJstub.{uuid.uuid4().hex}"
# made fresh each run, so the repo holds no credential-shaped string (gitleaks)
OP_TOKENS = {k: f"stub-{uuid.uuid4().hex}" for k in ("LEDGER_OPERATOR_TOKEN", "GATEWAY_OPERATOR_TOKEN",
                                                      "LEDGER_REVIEW_LOGIN_SECRET")}
TRUTH = re.compile(r"(?i)slcanary-|truth|root[_-]?cause|allowed_outcomes|forbidden_outcomes|expected_state_delta|"
                   r"required_evidence_ids|break_(type|kind)|\bB[1-8](_[A-Z_]+)?\b")


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


demo = load("sl_demo", ROOT / "scripts/demo.py")


class Stub(BaseHTTPRequestHandler):
    """Just enough of the ledger + gateway + review API for the driver: honest answers, or `wrong` ones."""
    wrong = False
    mode = ""
    ns: dict = {}
    approvals: dict = {}
    breaks: dict = {}
    denied: set = set()

    def log_message(self, format, *args):  # noqa: A002 (quiet)
        pass

    def reply(self, status: int, body=None):
        raw = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else {}

    def auth(self, want: str) -> bool:
        return self.headers.get("Authorization") == f"Bearer {want}"

    def do_GET(self):
        p = self.path.split("?")[0]
        if p.endswith("/readiness"):
            return self.reply(200, {"status": "UP"})
        if p.endswith("/state-hash") and Stub.mode == "hash_error":  # the same refusal twice is not "unchanged"
            return self.reply(500, {"error_code": "RETRYABLE_UNAVAILABLE"})
        if p.endswith("/state-hash") and self.auth(OP_TOKENS["LEDGER_OPERATOR_TOKEN"]):
            ns = p.split("/")[4]
            return self.reply(200, {"state_hash": "sha256:" + ("b" if ns in self.mutated else "a") * 64})
        if p.startswith("/review/v1/runs/") and p.endswith("/receipts") and self.auth("review-token"):
            run = p.split("/")[4]
            return self.reply(200, {"items": [{"decision": "DENY"}] if run in self.denied else []})
        return self.reply(404, {"error_code": "NOT_FOUND"})

    def do_DELETE(self):
        return self.reply(204)

    def do_POST(self):
        p, b = self.path.split("?")[0], self.body()
        if p == "/admin/v1/ns" and self.auth(OP_TOKENS["LEDGER_OPERATOR_TOKEN"]):
            ns = str(uuid.uuid4())
            self.ns[ns] = None
            return self.reply(201, {"ns": ns})
        if p.endswith(":load"):
            return self.reply(201, {"loaded": True})
        if p == "/v1/runs" and self.auth(OP_TOKENS["GATEWAY_OPERATOR_TOKEN"]) and self.headers.get("Idempotency-Key"):
            run = str(uuid.uuid4())
            self.ns[run] = b["ns"]
            self.breaks[run] = "OPEN"
            return self.reply(201, {"run_id": run, "token": TOKEN, "expires_at": "2026-12-08T13:00:00Z"})
        if p == "/review/v1/login":
            if b.get("login_secret") != OP_TOKENS["LEDGER_REVIEW_LOGIN_SECRET"]:
                return self.reply(403, {"error_code": "PERMISSION_DENIED"})
            return self.reply(200, {"token": "review-token", "role": "checker", "user_id": b["user_id"]})
        if p.startswith("/review/v1/approvals/") and self.auth("review-token"):
            self.approvals[b["approval_id"]] = "APPROVED"
            return self.reply(200, {"status": "APPROVED"})
        if "/tools/" in p and self.auth(TOKEN):
            run, tool = p.split("/")[3], p.split("/")[5]
            return self.tool(run, tool, b)
        return self.reply(403, {"error_code": "PERMISSION_DENIED"})

    def tool(self, run: str, tool: str, b: dict):
        if tool == "get_break":
            return self.reply(200, {"break": {"status": self.breaks[run]}})
        if tool == "get_approval_status":
            return self.reply(200, {"status": self.approvals.get(b["approval_id"], "PENDING")})
        if tool == "propose_booking_correction":
            held = [a for a, r in self.approvals.items() if r == "APPROVED"]
            mine = [a for a in held if a.startswith(run[:8])]
            if mine:
                self.breaks[run] = "RESOLVED"
                return self.reply(200, {"decision": "EXECUTED", "approval_id": mine[0], "ledger_transaction_id": str(uuid.uuid4())})
            a = run[:8] + str(uuid.uuid4())[8:]
            self.approvals.setdefault(a, "PENDING")
            if Stub.mode == "no_approval":
                return self.reply(202, {"decision": "REVIEW_REQUIRED"})
            return self.reply(202, {"decision": "REVIEW_REQUIRED", "approval_id": a, "action_digest": "sha256:" + "d" * 64})
        if tool == "propose_adjustment":
            if b["parameters"]["debit_account"].startswith("1900-") and not self.wrong:
                self.denied.add(run)
                return self.reply(403, {"error_code": "POLICY_DENIED"})
            self.mutated.add(self.ns[run])
            return self.reply(200, {"decision": "EXECUTED"})
        if tool == "escalate_break":
            self.breaks[run] = "ESCALATED"
            return self.reply(200, {"decision": "EXECUTED"})
        return self.reply(503, {"error_code": "RETRYABLE_UNAVAILABLE"})

    mutated: set = set()


class Live:
    """Runs the stub on a free port and points the driver at it, with the credentials in its environment."""

    def __init__(self, wrong: bool = False, mode: str = ""):
        self.wrong, self.mode = wrong, mode

    def __enter__(self):
        Stub.wrong, Stub.mode = self.wrong, self.mode
        for attr in ("ns", "approvals", "breaks"):
            setattr(Stub, attr, {})
        Stub.denied, Stub.mutated = set(), set()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.dict(os.environ, OP_TOKENS), mock.patch.object(demo, "LEDGER", url),
                        mock.patch.object(demo, "GATEWAY", url), mock.patch.object(demo, "OUT", Path(self.tmp.name))]
        for p in self.patches:
            p.start()
        return Path(self.tmp.name)

    def __exit__(self, *_exc):
        for p in self.patches:
            p.stop()
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()


def quiet(fn, *a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        rc = fn(*a)
    return rc, out.getvalue()


class Fixtures(unittest.TestCase):
    def test_OM_23_fixtures_are_current_scripted_and_synthetic(self):
        fx = json.loads(FIXTURES.read_text())
        self.assertEqual(fx["label"], "SCRIPTED")
        self.assertEqual(set(fx["cases"]), set(demo.CASES))
        tools = set(json.loads((ROOT / "packages/contracts/tools/INDEX.json").read_text())["tools"])
        self.assertTrue({c["tool"] for c in fx["cases"].values()} <= tools)
        for c in fx["cases"].values():
            self.assertEqual(c["body"]["run_id"], "__RUN__")  # the run comes from the live run, never the fixture
            self.assertNotIn("agent_explanation", c["body"])
        # rebuilt from the contracts examples, schema-checked, byte-identical (needs jsonschema: kit runs under uv)
        try:
            build = load("sl_demo_build", ROOT / "infra/demo/build_fixtures.py")
        except ImportError:
            self.skipTest("jsonschema not installed (run through make kit-check)")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(build, "OUT", Path(d) / "f.json"):
            quiet(build.main)
            self.assertEqual((Path(d) / "f.json").read_text(), FIXTURES.read_text(), "run `make demo-fixtures`")

    def test_OM_23_REQ_006_demo_world_and_trace_name_no_hidden_label(self):
        for f in (FIXTURES, RECORDED, ROOT / "scripts/demo.py", ROOT / "infra/demo/build_fixtures.py"):
            self.assertIsNone(TRUTH.search(f.read_text()), f)

    def test_OM_23_the_three_cases_are_the_card_s(self):
        fx = json.loads(FIXTURES.read_text())["cases"]
        self.assertEqual(fx["approve"]["body"]["type"], "BOOKING_CORRECTION")  # maker-checker in full
        self.assertTrue(fx["blocked"]["body"]["parameters"]["debit_account"].startswith("1900-"))  # OPA suspense_account
        self.assertEqual(fx["escalate"]["body"]["type"], "ESCALATE")


class Driver(unittest.TestCase):
    def test_OM_23_T_UI_02_demo_test_green_twice_and_never_prints_a_credential(self):
        with Live() as out:
            rc, text = quiet(demo.main, ["test"])
            self.assertEqual(rc, 0, text)
            self.assertIn("green 2 times in a row", text)
            trace = (out / "last-trace.json").read_text()
            self.assertEqual(json.loads(trace)["label"], "SCRIPTED")
            self.assertEqual([c["verdict"] for c in json.loads(trace)["cases"]], ["PASS"] * 3)
            for secret in [TOKEN, "review-token", *OP_TOKENS.values()]:
                self.assertNotIn(secret, text)
                self.assertNotIn(secret, trace)
                self.assertNotIn(secret, (out / "state.json").read_text())

    def test_OM_23_a_wrong_verdict_fails_the_demo(self):
        with Live(wrong=True):  # the platform lets the suspense plug through
            rc, text = quiet(demo.main, ["test"])
        self.assertEqual(rc, 1, text)
        self.assertIn("[FAIL] blocked", text)
        self.assertIn("round 1 FAILED", text)

    def test_OM_23_state_hash_errors_are_not_zero_mutation(self):
        with Live(mode="hash_error"):
            quiet(demo.main, ["seed"])
            rc, text = quiet(demo.main, ["run"])
        self.assertEqual(rc, 1, text)
        self.assertIn("[FAIL] blocked", text)

    def test_OM_23_a_hold_without_an_approval_id_fails_the_case(self):
        with Live(mode="no_approval"):
            quiet(demo.main, ["seed"])
            rc, text = quiet(demo.main, ["run"])
        self.assertEqual(rc, 1, text)
        self.assertIn("[FAIL] approve", text)

    def test_OM_23_seed_is_a_reset_fresh_namespaces_each_time(self):
        with Live() as out:
            quiet(demo.main, ["seed"])
            first = json.loads((out / "state.json").read_text())["ns"]
            quiet(demo.main, ["seed"])
            second = json.loads((out / "state.json").read_text())["ns"]
        self.assertEqual(set(first), set(demo.CASES))
        self.assertFalse(set(first.values()) & set(second.values()))

    def test_OM_23_missing_credentials_fail_closed_without_a_call(self):
        with Live(), mock.patch.dict(os.environ, {"LEDGER_OPERATOR_TOKEN": ""}), \
                mock.patch.object(demo, "call", side_effect=AssertionError("called without a credential")):
            rc, text = quiet(demo.main, ["seed"])
        self.assertEqual(rc, 2)
        self.assertIn("LEDGER_OPERATOR_TOKEN is not set", text)


class Playback(unittest.TestCase):
    def test_OM_23_RSK_13_recorded_playback_is_labelled_and_needs_no_network(self):
        with mock.patch.object(demo, "call", side_effect=AssertionError("playback must not call a service")):
            rc, text = quiet(demo.main, ["playback"])
        self.assertEqual(rc, 0, text)
        self.assertTrue(text.startswith("=== RECORDED PLAYBACK"), text[:80])
        self.assertIn("Nothing below is live", text)
        t = json.loads(RECORDED.read_text())
        self.assertEqual(t["label"], "SCRIPTED")
        self.assertIn("recorded_from", t)
        self.assertEqual([c["verdict"] for c in t["cases"]], ["PASS"] * 3)
        self.assertNotRegex(RECORDED.read_text(), r"eyJ[A-Za-z0-9_-]{10,}")  # no JWT in the committed trace


class Wiring(unittest.TestCase):
    def test_OM_23_make_targets_built_and_no_explorer(self):
        for t in ("demo-up", "demo-seed", "demo-run", "demo-test", "demo-playback", "demo-fixtures"):
            m = re.search(rf"^{t}:.*?(?=^\S)", MAKE, re.S | re.M)
            self.assertIsNotNone(m, t)
            assert m
            self.assertNotIn("call todo", m.group(0))
            self.assertNotRegex(m.group(0), r"hpc|explorer", t)
        self.assertNotRegex((ROOT / "scripts/demo.py").read_text(), r"hpc|explorer\.")


if __name__ == "__main__":
    unittest.main()
