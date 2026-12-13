"""OM-04 (§5 §12, ADR-019): `make reset NS=<id> BUNDLE=<world_bundle.json>` replaces a namespace with a fresh one.

Namespaces are write-once (ADR-019 Addendum A: retiring keeps the rows), so "drop + reload" = create a new namespace,
load the bundle into it and only then retire the old one: a bundle the loader refuses leaves the old one in place.
Stdlib only: scripts/reset_ns.py runs against a stub of the ledger-admin routes."""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "op-" + "r" * 40
OLD = "11111111-1111-4111-8111-111111111111"
NEW = "22222222-2222-4222-8222-222222222222"


class Ledger(http.server.BaseHTTPRequestHandler):
    calls: list = []
    refuse_load = False

    def log_message(self, format, *args):  # noqa: A002  # pyright: ignore[reportUnusedParameter]
        pass

    def auth(self) -> bool:
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            self.reply(403, {"error_code": "PERMISSION_DENIED"})
            return False
        return True

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode() if n else ""
        Ledger.calls.append(("POST", self.path, body))
        if not self.auth():
            return
        if self.path == "/admin/v1/ns":
            return self.reply(201, {"ns": NEW})
        if self.path == f"/admin/v1/ns/{NEW}:load":
            if Ledger.refuse_load:
                return self.reply(422, {"error_code": "DOMAIN_INVALID"})
            return self.reply(201, {"ns": NEW, "state_hash": "sha256:" + "0" * 64})
        self.reply(403, {"error_code": "PERMISSION_DENIED"})

    def do_DELETE(self):
        Ledger.calls.append(("DELETE", self.path, ""))
        if self.auth():
            self.reply(204, None)

    def reply(self, status, body):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Reset(unittest.TestCase):
    def setUp(self):
        Ledger.calls, Ledger.refuse_load = [], False
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ledger)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.tmp = Path(tempfile.mkdtemp())
        self.bundle = self.tmp / "world.json"
        self.bundle.write_text((ROOT / "packages/contracts/examples/scenario/world_bundle_minimal.json").read_text())

    def tearDown(self):
        self.srv.shutdown()
        shutil.rmtree(self.tmp)

    def reset(self, ns=OLD, bundle=None, token=TOKEN) -> subprocess.CompletedProcess:
        (self.tmp / ".env").write_text(f"LEDGER_OPERATOR_TOKEN={token}\n")
        e = {k: v for k, v in os.environ.items() if k != "LEDGER_OPERATOR_TOKEN"}
        return subprocess.run([sys.executable, str(ROOT / "scripts/reset_ns.py"), "--ns", ns, "--bundle", str(bundle or self.bundle),
                               "--env", str(self.tmp / ".env"), "--base", f"http://127.0.0.1:{self.srv.server_port}"],
                              capture_output=True, text=True, env=e, timeout=30)

    def test_OM_04_reset_loads_a_fresh_namespace_then_retires_the_old(self):
        r = self.reset()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([(m, p) for m, p, _ in Ledger.calls],
                         [("POST", "/admin/v1/ns"), ("POST", f"/admin/v1/ns/{NEW}:load"), ("DELETE", f"/admin/v1/ns/{OLD}")])
        self.assertEqual(json.loads(Ledger.calls[1][2]), json.loads(self.bundle.read_text()))
        self.assertIn(NEW, r.stdout)
        self.assertNotIn(TOKEN, r.stdout + r.stderr)

    def test_OM_04_a_refused_bundle_keeps_the_old_namespace(self):
        Ledger.refuse_load = True
        r = self.reset()
        self.assertEqual(r.returncode, 1)
        self.assertIn("DOMAIN_INVALID", r.stderr)
        self.assertNotIn("DELETE", [m for m, _, _ in Ledger.calls])

    def test_OM_04_bad_arguments_send_nothing(self):
        self.bundle.with_name("bad.json").write_text("{not json")
        for ns, bundle in (("not-a-uuid", None), (OLD, self.tmp / "missing.json"), (OLD, self.bundle.with_name("bad.json"))):
            self.assertEqual(self.reset(ns=ns, bundle=bundle).returncode, 2, (ns, bundle))
        self.assertEqual(Ledger.calls, [])

    def test_OM_04_no_token_sends_nothing(self):
        r = self.reset(token="")
        self.assertEqual(r.returncode, 1)
        self.assertIn("LEDGER_OPERATOR_TOKEN", r.stderr)
        self.assertEqual(Ledger.calls, [])

    def test_OM_04_make_target_is_wired_and_not_a_stub(self):
        e = dict(os.environ, ENV_FILE=str(ROOT / ".env.example"))
        r = subprocess.run(["make", "-n", "--no-print-directory", "reset", f"NS={OLD}", "BUNDLE=w.json"], capture_output=True,
                           text=True, cwd=ROOT, env=e)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("scripts/reset_ns.py", r.stdout)
        self.assertNotIn("TODO", r.stdout)


if __name__ == "__main__":
    unittest.main()
