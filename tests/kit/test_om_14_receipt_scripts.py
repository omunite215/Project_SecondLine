"""OM-14 review #100 (ADR-018, KG-12): the receipt public-key list `make bootstrap` writes, and `make export-receipts`.
Run by the kit (KIT_PY has jsonschema + cryptography)."""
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
TOKEN = "op-" + "t" * 40


def validate(schema: str, doc) -> list[str]:
    from jsonschema import Draft202012Validator  # pyright: ignore[reportMissingImports]
    from referencing import Registry, Resource  # pyright: ignore[reportMissingImports]
    docs = [json.loads(f.read_text()) for f in C.rglob("*.schema.json")]
    reg = Registry().with_resources((d["$id"], Resource.from_contents(d)) for d in docs)
    s = json.loads((C / schema).read_text())
    return [e.message for e in Draft202012Validator(s, registry=reg).iter_errors(doc)]


def jwk(path: Path, kid: str, private: bool = False) -> None:
    k = {"kty": "OKP", "crv": "Ed25519", "kid": kid, "x": "gFfVY-M8Da002NL31BsC0ZJcow1wKOgcrNY7mTS620U"}
    if private:
        k["d"] = "A" * 43
    path.write_text(json.dumps(k))


class ReceiptKeys(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def keys(self, pub: Path, out: Path) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "scripts/receipt_keys.py"), str(pub), str(out)], capture_output=True, text=True)

    def test_OM_14_bootstrap_writes_a_contracted_public_key_list(self):
        jwk(self.tmp / "k.pub.jwk", "sl-receipt-local-v1")
        r = self.keys(self.tmp / "k.pub.jwk", self.tmp / "list.json")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads((self.tmp / "list.json").read_text())
        self.assertEqual(validate("receipts/public_keys.schema.json", doc), [])
        self.assertEqual([k["key_id"] for k in doc["keys"]], ["sl-receipt-local-v1"])
        self.assertIsNone(doc["keys"][0]["not_after"])
        self.assertNotIn('"d"', (self.tmp / "list.json").read_text())

    def test_OM_14_a_private_jwk_is_refused_and_nothing_is_written(self):
        jwk(self.tmp / "k.jwk", "sl-receipt-local-v1", private=True)
        r = self.keys(self.tmp / "k.jwk", self.tmp / "list.json")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / "list.json").exists())
        self.assertNotIn("A" * 43, r.stdout + r.stderr)

    def test_OM_14_rerun_keeps_the_list_and_a_different_key_is_refused(self):
        jwk(self.tmp / "k.pub.jwk", "sl-receipt-local-v1")
        self.assertEqual(self.keys(self.tmp / "k.pub.jwk", self.tmp / "list.json").returncode, 0)
        before = (self.tmp / "list.json").read_text()
        self.assertEqual(self.keys(self.tmp / "k.pub.jwk", self.tmp / "list.json").returncode, 0)
        self.assertEqual((self.tmp / "list.json").read_text(), before, "not_before must not move on a re-run")
        other = json.loads((self.tmp / "k.pub.jwk").read_text()) | {"x": "B" * 43}
        (self.tmp / "o.pub.jwk").write_text(json.dumps(other))
        r = self.keys(self.tmp / "o.pub.jwk", self.tmp / "list.json")
        self.assertNotEqual(r.returncode, 0, "a regenerated key must not silently replace the pinned list")
        self.assertEqual((self.tmp / "list.json").read_text(), before)


class Ledger(http.server.BaseHTTPRequestHandler):
    """A stub of the two ledger-admin routes, serving the contracts example receipt 5 times in pages of 2."""
    chain: list = []
    seen_auth: list = []

    def log_message(self, format, *args):  # noqa: A002 (the base signature)
        pass

    def do_GET(self):
        Ledger.seen_auth.append(self.headers.get("Authorization"))
        if self.path == "/elsewhere":
            return self.reply(200, {"run_id": "x", "items": [], "next_after_seq": None})
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self.reply(403, {"error_code": "PERMISSION_DENIED"})
        path, _, query = self.path.partition("?")
        q = dict(p.split("=", 1) for p in query.split("&") if p)
        run = path.split("/")[6]
        if q.get("after_seq") == "redirect":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/elsewhere")
            self.end_headers()
            return
        if path.endswith("/checkpoints"):
            return self.reply(200, {"run_id": run, "items": []})
        after, limit = int(q.get("after_seq", 0)), int(q.get("limit", 200))
        items = Ledger.chain[after:after + limit]
        more = after + limit < len(Ledger.chain)
        self.reply(200, {"run_id": run, "items": items, "next_after_seq": after + limit if more else None})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ExportReceipts(unittest.TestCase):
    NS = "11111111-1111-4111-8111-111111111111"
    RUN = "22222222-2222-4222-8222-222222222222"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        base = json.loads((C / "examples/receipts/decision_receipt_executed.json").read_text())
        base.pop("x-validates")
        Ledger.chain = [dict(base, receipt_id=f"00000000-0000-4000-8000-00000000000{i}") for i in range(5)]
        Ledger.seen_auth = []
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ledger)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        shutil.rmtree(self.tmp)

    def export(self, env: Path, *extra) -> subprocess.CompletedProcess:
        e = {k: v for k, v in os.environ.items() if k != "LEDGER_OPERATOR_TOKEN"}
        return subprocess.run([sys.executable, str(ROOT / "scripts/export_receipts.py"), "--ns", self.NS, "--run", self.RUN,
                               "--out", str(self.tmp / "run.jsonl"), "--env", str(env), "--limit", "2",
                               "--base", f"http://127.0.0.1:{self.srv.server_port}", *extra], capture_output=True, text=True, env=e)

    def test_OM_14_export_follows_pages_into_jsonl_in_chain_order(self):
        (self.tmp / ".env").write_text(f"LEDGER_OPERATOR_TOKEN={TOKEN}\n")
        r = self.export(self.tmp / ".env")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = (self.tmp / "run.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(l)["receipt_id"] for l in lines], [c["receipt_id"] for c in Ledger.chain])
        self.assertEqual(json.loads((self.tmp / "run.jsonl.checkpoints.json").read_text()), {"run_id": self.RUN, "items": []})
        self.assertEqual(len(Ledger.seen_auth), 4, "3 receipt pages of 2 + the checkpoints")
        self.assertNotIn(TOKEN, r.stdout + r.stderr)

    def test_OM_14_a_refused_export_fails_without_echoing_the_token_or_writing_a_partial_file(self):
        (self.tmp / ".env").write_text("LEDGER_OPERATOR_TOKEN=" + "w" * 40 + "\n")
        r = self.export(self.tmp / ".env")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("403", r.stderr)
        self.assertNotIn("w" * 40, r.stdout + r.stderr)
        self.assertFalse((self.tmp / "run.jsonl").exists())

    def test_OM_14_a_redirect_is_refused_so_the_token_never_follows_it(self):
        (self.tmp / ".env").write_text(f"LEDGER_OPERATOR_TOKEN={TOKEN}\n")
        Ledger.chain = Ledger.chain[:2]
        orig = Ledger.reply

        def first_page_points_on(handler, status, body):
            if body.get("next_after_seq") is None and "items" in body and len(body["items"]) == 2:
                body = dict(body, next_after_seq="redirect")
            orig(handler, status, body)
        Ledger.reply = first_page_points_on
        try:
            r = self.export(self.tmp / ".env")
        finally:
            Ledger.reply = orig
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("302", r.stderr)
        self.assertEqual(len(Ledger.seen_auth), 2, "the redirect target was never requested")
        self.assertFalse((self.tmp / "run.jsonl").exists())

    def test_OM_14_export_refuses_without_a_token(self):
        (self.tmp / ".env").write_text("LEDGER_OPERATOR_TOKEN=\n")
        r = self.export(self.tmp / ".env")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(Ledger.seen_auth, [], "nothing is sent without a credential")


if __name__ == "__main__":
    unittest.main()
