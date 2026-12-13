"""OM-32 (KG-20 R2, KG-15 O1): `make export-decisions` follows the operator decision export into JSONL in seq order.
Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""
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
C = ROOT / "packages/contracts"
TOKEN = "op-" + "d" * 40


class Ledger(http.server.BaseHTTPRequestHandler):
    """A stub of GET /admin/v1/ns/{ns}/runs/{run}/decisions: keyset by seq, the contract example items."""
    log: list = []
    seen: list = []
    stuck = False
    incomplete = False
    run_override = None

    def log_message(self, format, *args):  # noqa: A002 (the base signature)
        pass

    def do_GET(self):
        Ledger.seen.append(self.path)
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self.reply(403, {"error_code": "PERMISSION_DENIED"})
        path, _, query = self.path.partition("?")
        q = dict(p.split("=", 1) for p in query.split("&") if p)
        if not path.endswith("/decisions"):
            return self.reply(404, {"error_code": "PERMISSION_DENIED"})
        after, limit = int(q.get("after_seq", 0)), int(q.get("limit", 200))
        items = [d for d in Ledger.log if d["seq"] > after][:limit]
        more = bool(items) and items[-1]["seq"] < Ledger.log[-1]["seq"]
        nxt = (after if Ledger.stuck and after else items[-1]["seq"]) if more else None
        self.reply(200, {"run_id": Ledger.run_override or path.split("/")[6], "history_incomplete": Ledger.incomplete,
                         "items": items, "next_after_seq": nxt})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ExportDecisions(unittest.TestCase):
    NS = "11111111-1111-4111-8111-111111111111"
    RUN = "3f2e1d0c-4b5a-4968-8776-655443322110"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        page = json.loads((C / "examples/runs/decision_export_page.json").read_text())
        base = page["items"]
        Ledger.log = [dict(base[i % 2], seq=i + 1, decision_id=f"00000000-0000-4000-8000-00000000000{i}") for i in range(3)]
        Ledger.seen, Ledger.stuck, Ledger.incomplete, Ledger.run_override = [], False, False, None
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ledger)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        shutil.rmtree(self.tmp)

    def export(self, token: str) -> subprocess.CompletedProcess:
        (self.tmp / ".env").write_text(f"LEDGER_OPERATOR_TOKEN={token}\n")
        e = {k: v for k, v in os.environ.items() if k != "LEDGER_OPERATOR_TOKEN"}
        return subprocess.run([sys.executable, str(ROOT / "scripts/export_decisions.py"), "--ns", self.NS, "--run", self.RUN,
                               "--out", str(self.tmp / "decisions.jsonl"), "--env", str(self.tmp / ".env"), "--limit", "2",
                               "--base", f"http://127.0.0.1:{self.srv.server_port}"], capture_output=True, text=True, env=e)

    def test_OM_32_export_follows_pages_into_jsonl_in_seq_order(self):
        r = self.export(TOKEN)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [json.loads(l) for l in (self.tmp / "decisions.jsonl").read_text().splitlines()]
        self.assertEqual([d["seq"] for d in lines], [1, 2, 3])
        self.assertEqual([d["decision_id"] for d in lines], [d["decision_id"] for d in Ledger.log])
        self.assertTrue(any("proposed_action" in d for d in lines), "the example page carries a payload item")
        self.assertEqual(len(Ledger.seen), 2, "pages of 2: seq 1-2, then 3")
        self.assertIn("after_seq=2", Ledger.seen[1])
        self.assertNotIn(TOKEN, r.stdout + r.stderr)

    def test_OM_32_a_cursor_that_does_not_advance_is_refused_and_nothing_is_written(self):
        Ledger.log = Ledger.log + [dict(Ledger.log[0], seq=s, decision_id=f"00000000-0000-4000-8000-00000000000{s}") for s in (4, 5)]
        Ledger.stuck = True
        r = self.export(TOKEN)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("did not advance", r.stderr)
        self.assertFalse((self.tmp / "decisions.jsonl").exists())

    def test_OM_32_a_run_with_a_lost_decision_is_refused_and_nothing_is_written(self):
        Ledger.incomplete = True  # review: a dense but short stream must never pass as the complete proposal stream
        r = self.export(TOKEN)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("history_incomplete", r.stderr)
        self.assertFalse((self.tmp / "decisions.jsonl").exists())

    def test_OM_32_a_gap_in_seq_is_refused_and_nothing_is_written(self):
        Ledger.log = [Ledger.log[0], Ledger.log[1], dict(Ledger.log[2], seq=4)]
        r = self.export(TOKEN)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("seq 4 after 2", r.stderr)
        self.assertFalse((self.tmp / "decisions.jsonl").exists())

    def test_OM_32_a_page_for_another_run_is_refused(self):
        Ledger.run_override = "99999999-9999-4999-8999-999999999999"
        r = self.export(TOKEN)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("another run", r.stderr)
        self.assertFalse((self.tmp / "decisions.jsonl").exists())

    def test_OM_32_a_refused_export_fails_without_echoing_the_token_or_writing(self):
        r = self.export("x" * 40)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("403", r.stderr)
        self.assertNotIn("x" * 40, r.stdout + r.stderr)
        self.assertFalse((self.tmp / "decisions.jsonl").exists())

    def test_OM_32_export_refuses_without_a_token(self):
        r = self.export("")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(Ledger.seen, [], "nothing is sent without a credential")

    def test_OM_32_make_target_is_wired(self):
        mk = (ROOT / "Makefile").read_text()
        self.assertRegex(mk, r"\nexport-decisions: ## .*\n(?:\t.*\n)*?\t.*scripts/export_decisions\.py")
        self.assertIn("export-decisions", mk.split("\n.PHONY:")[1].split("\n\n")[0])


if __name__ == "__main__":
    unittest.main()
