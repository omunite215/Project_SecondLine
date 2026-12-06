"""SH-08 part 2 (ADR-018, OM-14): Ed25519 signature + checkpoint vectors.

Expected verdicts are hard-coded here, so the generator can't confirm itself. The Java side reproduces the same
signatures and checkpoint hash (services/ledger OM_14_SignatureVectorsTest), so two implementations agree on them.
"""
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VEC = ROOT / "packages/contracts/test-vectors/receipts/signatures.json"
GEN = ROOT / "scripts/signature_vectors.py"
spec = importlib.util.spec_from_file_location("signature_vectors", GEN)
sv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sv)

EXPECTED = {
    "good": "ok",
    "forged_signature": "BAD_SIGNATURE",
    "unknown_key_id": "UNKNOWN_KEY",
    "count_edited_after_signing": "BAD_SIGNATURE",
    "dropped_tail_before_checkpoint": "TRUNCATED",
    "checkpoint_names_another_head": "CHECKPOINT_MISMATCH",
    "checkpoint_missing_signature": "MALFORMED",
}


class SignatureVectors(unittest.TestCase):
    v = json.loads(VEC.read_text())
    keys = {sv.KEY_ID: v["test_key"]["public_jwk"]["x"]}
    chain = [e["receipt"] for e in sv.rv.chain_vectors()["receipts"]]

    def test_SH_08_vectors_are_fresh(self):
        r = subprocess.run([sys.executable, str(GEN), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_SH_08_every_receipt_signature_verifies_against_the_public_key_only(self):
        self.assertEqual(len(self.v["receipt_signatures"]), 5)
        for s, r in zip(self.v["receipt_signatures"], self.chain):
            self.assertEqual(s["receipt_hash"], r["receipt_hash"])
            self.assertEqual(sv.verify_signature(self.keys, sv.KEY_ID, s["receipt_hash"], s["signature"]), "ok")

    def test_SH_08_tamper_verdicts(self):
        got = {t["name"]: t["expect"] for t in self.v["tamper"]}
        self.assertEqual(got, EXPECTED)
        for t in self.v["tamper"]:
            chain = self.chain if t["chain"] == "full" else self.chain[:4]
            self.assertEqual(sv.verify_checkpoint(chain, t["checkpoint"], self.keys)["verdict"], EXPECTED[t["name"]], t["name"])
        self.assertTrue(set(EXPECTED.values()) <= set(self.v["verdicts"]))

    def test_SH_08_receipts_after_the_checkpoint_are_reported_unanchored(self):
        cp = dict(self.v["checkpoint"]["checkpoint"])
        cp.pop("signature")
        cp["count"] = 4
        cp["last_receipt_hash"] = self.chain[3]["receipt_hash"]
        cp["signature"] = sv.sign(sv.test_key(), sv.checkpoint_hash(cp))
        out = sv.verify_checkpoint(self.chain, cp, self.keys)
        self.assertEqual(out["verdict"], "ok")
        self.assertIn("not anchored", out["limitation"])

    def test_SH_08_checkpoint_matches_its_schema_and_key_is_test_only(self):
        from jsonschema import Draft202012Validator
        from referencing import Registry, Resource
        c = ROOT / "packages/contracts"
        reg = Registry().with_resources(
            (json.loads(p.read_text())["$id"], Resource.from_contents(json.loads(p.read_text())))
            for p in c.rglob("*.schema.json"))
        schema = json.loads((c / "receipts/checkpoint.schema.json").read_text())
        errors = list(Draft202012Validator(schema, registry=reg).iter_errors(self.v["checkpoint"]["checkpoint"]))
        self.assertEqual(errors, [])
        self.assertIn("-test-", self.v["test_key"]["public_jwk"]["kid"])


if __name__ == "__main__":
    unittest.main()
