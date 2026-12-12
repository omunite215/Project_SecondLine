"""SH-06 decisions (c) and (h), OM-17 (§13 H2(3), MET-09, NFR-08): the per-call on-path sample the H2 latency test is
computed from. Raw per-call values, decimal strings, joined to the decision log by request_id; ns_export unchanged
(the state hash must not move)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
C = ROOT / "packages/contracts"
load = lambda p: json.loads((C / p).read_text())  # noqa: E731
DEC = "../common.schema.json#/$defs/decimal"


class OnPathContract(unittest.TestCase):
    def test_SH_06_h_sample_is_raw_per_call_decimal_strings(self):
        s = load("runs/onpath_sample.schema.json")
        self.assertFalse(s["additionalProperties"])
        for k in ("request_id", "run_id", "tool", "http_status", "controls", "onpath_ms", "ledger_ms", "decision_log_ms", "at"):
            self.assertIn(k, s["required"], k)
        for k in ("onpath_ms", "ledger_ms", "decision_log_ms"):
            self.assertEqual(s["properties"][k]["pattern"], r"^(0|[1-9][0-9]*)\.[0-9]{3}$", k)  # ms, 3 dp = µs, >= 0

    def test_SH_06_h_the_join_key_request_id_is_in_both_shapes(self):
        self.assertIn("request_id", load("runs/onpath_sample.schema.json")["properties"])
        d = load("runs/decision_log_entry.schema.json")
        self.assertIn("request_id", d["properties"])
        self.assertNotIn("request_id", d["required"])  # additive: older entries have none

    def test_SH_06_ns_export_does_not_carry_samples(self):
        self.assertEqual(sorted(load("scenario/ns_export.schema.json")["required"]),
                         sorted(["export_version", "ns", "snapshot_hash", "state_version", "cash_balances", "security_balances"]))

    def test_SH_06_routes_append_internal_and_read_admin(self):
        internal = (C / "openapi/ledger-internal.yaml").read_text()
        admin = (C / "openapi/ledger-admin.yaml").read_text()
        self.assertIn("/internal/v1/ns/{ns}/onpath-samples:", internal)
        self.assertIn("/admin/v1/ns/{ns}/runs/{run_id}/onpath-samples:", admin)
        self.assertIn("2.15.0 (OM-17 SH-06", (C / "CLAUDE.md").read_text())


if __name__ == "__main__":
    unittest.main()
