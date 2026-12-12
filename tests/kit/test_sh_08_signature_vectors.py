"""SH-08 part 2 (ADR-018, OM-14): Ed25519 signature + checkpoint vectors.

Expected verdicts are hard-coded here, so the generator can't confirm itself. The Java side reproduces the same
signatures and checkpoint hash (services/ledger OM_14_SignatureVectorsTest), so two implementations agree on them.
"""
import importlib.util
import json
import os
import shutil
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

# per-receipt signature tampering (SH-08 part 2 completion): one signature must have exactly one spelling, so the
# encoding cases catch lenient base64url decoders (Python drops non-alphabet chars; padding / trailing bits vary)
RECEIPT_EXPECTED = {
    "good": "ok",
    "forged_signature": "BAD_SIGNATURE",
    "signature_of_another_receipt": "BAD_SIGNATURE",
    "hash_edited_after_signing": "BAD_SIGNATURE",
    "unknown_key_id": "UNKNOWN_KEY",
    "truncated_signature": "BAD_SIGNATURE",
    "padded_signature": "BAD_SIGNATURE",
    "non_alphabet_char": "BAD_SIGNATURE",
    "non_canonical_trailing_bits": "BAD_SIGNATURE",
}

UV = ["uv", "run", "-q", "--with", "jsonschema==4.26.0", "python"]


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

    @unittest.skipUnless(shutil.which("uv") or os.environ.get("CI"), "uv not installed")  # CI: fail, never skip
    def test_SH_08_checkpoint_matches_its_schema_and_key_is_test_only(self):
        code = (
            "import json,sys\n"
            "from pathlib import Path\n"
            "from jsonschema import Draft202012Validator\n"
            "from referencing import Registry, Resource\n"
            "root=Path(sys.argv[1]); docs=[json.loads(p.read_text()) for p in root.rglob('*.schema.json')]\n"
            "reg=Registry().with_resources((d['$id'],Resource.from_contents(d)) for d in docs)\n"
            "s=json.loads((root/'receipts/checkpoint.schema.json').read_text())\n"
            "v=json.loads((root/'test-vectors/receipts/signatures.json').read_text())\n"
            "bad=[e.message for e in Draft202012Validator(s,registry=reg).iter_errors(v['checkpoint']['checkpoint'])]\n"
            "print(bad); sys.exit(1 if bad else 0)\n")
        r = subprocess.run(UV + ["-c", code, str(ROOT / "packages/contracts")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("-test-", self.v["test_key"]["public_jwk"]["kid"])

class ReceiptSignatureTamper(unittest.TestCase):
    v = json.loads(VEC.read_text())
    keys = {sv.KEY_ID: v["test_key"]["public_jwk"]["x"]}

    def test_SH_08_receipt_signature_tamper_cases_are_exactly_the_expected_set(self):
        self.assertEqual([t["name"] for t in self.v["receipt_signature_tamper"]], list(RECEIPT_EXPECTED))

    def test_SH_08_receipt_signature_tamper_verdicts(self):
        for t in self.v["receipt_signature_tamper"]:
            self.assertIn(t["expect"], self.v["verdicts"], t["name"])
            self.assertEqual(t["expect"], RECEIPT_EXPECTED[t["name"]], t["name"])
            self.assertEqual(sv.verify_signature(self.keys, t["signature_key_id"], t["receipt_hash"], t["signature"]),
                             RECEIPT_EXPECTED[t["name"]], t["name"])

    def test_SH_08_the_encoding_cases_would_fool_a_lenient_decoder(self):
        # proves the vectors bite: Python's default decoder maps them to the good signature's bytes
        import base64
        by = {t["name"]: t for t in self.v["receipt_signature_tamper"]}
        good = base64.urlsafe_b64decode(by["good"]["signature"] + "==")
        for name in ("non_alphabet_char", "non_canonical_trailing_bits", "padded_signature"):
            sig = by[name]["signature"]
            self.assertEqual(base64.urlsafe_b64decode(sig + "=="), good, name)  # the usual "re-pad and decode"
            self.assertEqual(by[name]["receipt_hash"], by["good"]["receipt_hash"], name)

    def test_SH_08_only_the_canonical_86_char_spelling_decodes(self):
        good = self.v["receipt_signature_tamper"][0]["signature"]
        self.assertEqual(len(sv.unb64u(good)), 64)
        for bad in (good + "=", good[:40] + "*" + good[40:], good[:-1] + chr(ord(good[-1]) + 1), good[:-1]):  # 85 chars: no length
            with self.assertRaises(ValueError, msg=bad):
                sv.unb64u(bad)


if __name__ == "__main__":
    unittest.main()
