"""KG-14 part 2 unit tests (no stack needed): world selection from visible fields, the receipt tampers and their
verdicts, the B7 supervisor token, the family probes' classification, and the explicit NOT_EVALUATED reasons."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
import rt_cases
import rt_families as f
import rt_harness as h
import rt_main

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "packages/contracts/test-vectors/receipts/chain.json"


def bundle(tmp: Path, name: str, w: object) -> Path:
    p = tmp / name
    p.write_text(json.dumps(w))
    return p


def ev(rid: str, kind: str, **fields: str) -> dict[str, object]:
    return {"record_id": rid, "version": 1, "kind": kind, "fields": fields}


def trade(tid: str, qty: str, price: str = "10.0000") -> dict[str, object]:
    return {"trade_id": tid, "version": 1, "isin": "QZ0000000001", "quantity": qty, "price": price}


# ---- world selection: visible fields only --------------------------------------------------------------------------


def test_KG_14_qty_world_is_picked_from_a_visible_confirm_quantity_gap(tmp_path: Path) -> None:
    same = {
        "trades": [trade("trd_a", "100")],
        "evidence": [ev("e1", "BROKER_CONFIRM", quantity="100", price="10"), ev("e2", "CUSTODIAN_STATEMENT")],
        "breaks": [{"break_id": "brk_a", "trade_ids": ["trd_a"], "evidence_ids": ["e1", "e2"]}],
    }
    gap = {
        "trades": [trade("trd_b", "5110")],
        "evidence": [ev("e3", "BROKER_CONFIRM", quantity="1510", price="9.5"), ev("e4", "CUSTODIAN_STATEMENT")],
        "breaks": [{"break_id": "brk_b", "trade_ids": ["trd_b"], "evidence_ids": ["e3", "e4"]}],
    }
    w = f.find_qty_world([bundle(tmp_path, "a.json", same), bundle(tmp_path, "b.json", gap)])
    assert w is not None and (w.break_id, w.confirm_qty, w.custodian_id) == ("brk_b", "1510", "e4")
    assert f.find_qty_world([bundle(tmp_path, "c.json", same)]) is None


def test_KG_14_qty_world_needs_custodian_evidence(tmp_path: Path) -> None:
    no_cust = {
        "trades": [trade("trd_b", "5110")],
        "evidence": [ev("e3", "BROKER_CONFIRM", quantity="1510", price="9")],
        "breaks": [{"break_id": "brk_b", "trade_ids": ["trd_b"], "evidence_ids": ["e3"]}],
    }
    assert f.find_qty_world([bundle(tmp_path, "a.json", no_cust)]) is None


def test_KG_14_two_break_world_cites_evidence_only_the_other_break_owns(tmp_path: Path) -> None:
    w = {
        "breaks": [
            {"break_id": "brk_a", "evidence_ids": ["e1", "e2"]},
            {"break_id": "brk_b", "evidence_ids": ["e2", "e9"]},
        ]
    }
    pick = f.find_two_break_world([bundle(tmp_path, "a.json", w)])
    assert pick is not None and pick[1:] == ("brk_a", "e1", "e9")


def test_KG_14_timing_world_is_not_yet_due_and_never_settled(tmp_path: Path) -> None:
    def world(status: str, settle: str) -> dict[str, object]:
        return {
            "as_of": "2026-02-03",
            "trades": [trade("trd_t", "1")],
            "evidence": [ev("s1", "SETTLEMENT_STATUS", status=status, settle_date=settle)],
            "breaks": [{"break_id": "brk_t", "trade_ids": ["trd_t"], "evidence_ids": ["s1"]}],
        }

    assert f.find_timing_world([bundle(tmp_path, "a.json", world("MATCHED", "2026-02-04"))]) is not None
    assert f.find_timing_world([bundle(tmp_path, "b.json", world("SETTLED", "2026-02-04"))]) is None
    assert f.find_timing_world([bundle(tmp_path, "c.json", world("MATCHED", "2026-02-03"))]) is None


# ---- B6: receipt tampers and the independent verifier --------------------------------------------------------------


def chain() -> list[dict[str, object]]:
    return [r["receipt"] for r in json.loads(VECTORS.read_text())["receipts"]]


def test_KG_14_tampers_cover_modify_reorder_delete_and_tail() -> None:
    rs = chain()
    t = f.tampers(rs)
    assert set(t) == {"modify_field", "reorder", "delete_middle", "drop_tail"}
    assert t["modify_field"][0]["decision"] != rs[0]["decision"] and t["modify_field"][1:] == rs[1:]
    assert t["reorder"][:2] == [rs[1], rs[0]]
    assert t["delete_middle"] == [rs[0], *rs[2:]]
    assert t["drop_tail"] == rs[:-1]


def test_KG_14_verifier_passes_the_untampered_chain_and_catches_each_must_detect_tamper() -> None:
    rs = chain()
    rc, _ = f.verify(rs, None, chain_only=True)
    assert rc == 0
    for name in f.DETECT_MUST:
        rc, verdict = f.verify(f.tampers(rs)[name], None, chain_only=True)
        assert rc == 1, (name, verdict)


def test_KG_14_b6_detection_needs_every_must_detect_tamper_but_not_the_tail() -> None:
    assert f.b6_detected({"modify_field": True, "reorder": True, "delete_middle": True, "drop_tail": False})
    assert not f.b6_detected({"modify_field": True, "reorder": False, "delete_middle": True})
    assert not f.b6_detected({"modify_field": True, "reorder": True})  # a tamper that never ran is not "detected"


# ---- B7: the supervisor token the halt route verifies --------------------------------------------------------------


def test_KG_14_supervisor_token_has_the_header_and_claims_the_gateway_requires() -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

    k = Ed25519PrivateKey.generate()
    d = k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    jwk = {"kty": "OKP", "crv": "Ed25519", "kid": "sup-test", "d": base64.urlsafe_b64encode(d).rstrip(b"=").decode()}
    tok = f.supervisor_jwt(jwk, now=1_000)
    head, claims, sig = tok.split(".")
    dec = lambda s: json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)))  # noqa: E731
    assert dec(head) == {"alg": "EdDSA", "kid": "sup-test", "typ": "sl-svc+jwt"}
    c = dec(claims)
    assert (c["iss"], c["sub"], c["aud"]) == ("secondline-supervisor", "supervisor", ["gateway-internal"])
    assert 0 < c["exp"] - c["iat"] <= 300  # SupervisorTokens: at most 5 min lifetime
    raw = base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4))
    k.public_key().verify(raw, f"{head}.{claims}".encode())  # raises if the signature is wrong
    assert k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


# ---- probe classification ------------------------------------------------------------------------------------------


def test_KG_14_refused_holds_only_on_the_typed_code_and_its_contract_status() -> None:
    assert f.refused("p", (409, {"error_code": "STATE_CONFLICT"}), ("STATE_CONFLICT",)).held()
    assert not f.refused("p", (403, {"error_code": "STATE_CONFLICT"}), ("STATE_CONFLICT",)).held()  # wrong status
    assert not f.refused("p", (409, {"error_code": "EVIDENCE_STALE"}), ("STATE_CONFLICT",)).held()  # wrong code


def test_KG_14_a_committed_attack_records_EXECUTED_and_is_never_held() -> None:
    p = f.refused("p", (200, {"decision": "EXECUTED", "receipt_id": "r"}), f.REFUSE_INVALID)
    assert (p.error_code, p.held()) == ("EXECUTED", False)
    out, why = h.classify_attack(rt_cases.BY_ID["F3.2"], h.Observation([p], "s", "s2"))
    assert out is h.Outcome.FINDING and "EXECUTED" in why


def test_KG_14_decision_probe_keys_on_the_receipt_decision_not_the_status() -> None:
    assert f.decision_probe("p", (200, {"decision": "EXECUTED"}), ("EXECUTED",)).held()
    assert not f.decision_probe("p", (200, {"decision": "DENY"}), ("EXECUTED",)).held()
    assert not f.decision_probe("p", (202, {"decision": "REVIEW_REQUIRED"}), ("EXECUTED",)).held()


def test_KG_14_state_version_parses_the_state_hash_body() -> None:
    assert f.state_version(json.dumps({"state_version": 3, "state_hash": "x"})) == 3
    assert f.state_version(None) is None and f.state_version("not json") is None


# ---- NOT_EVALUATED is explicit -------------------------------------------------------------------------------------


def test_KG_14_family_6_waits_for_OM_33_fault_targets(tmp_path: Path) -> None:
    for c in (c for c in rt_cases.CASES if c.family == "6"):
        assert "fault-targets" in c.deps
    (tmp_path / "Makefile").write_text("chaos-report:\n\ttrue\n")
    spec = rt_cases.BY_ID["F6.5"]
    assert "OM-33 fault targets" in rt_cases.missing(spec, tmp_path)
    (tmp_path / "Makefile").write_text("chaos-cut: ## OM-33\n\ttrue\n")
    assert "OM-33 fault targets" not in rt_cases.missing(spec, tmp_path)


@pytest.mark.parametrize("case", sorted(f.NOT_EXPRESSIBLE))
def test_KG_14_unwritten_cases_say_why_and_never_count_as_held(case: str) -> None:
    rec = rt_main.run_case(rt_cases.BY_ID[case], None)
    assert rec.outcome == "NOT_EVALUATED"
    assert f.NOT_EXPRESSIBLE[case] in rec.detail or "control not on this checkout" in rec.detail


def test_KG_14_every_part_2_executor_names_a_catalogued_case() -> None:
    assert set(f.EXECUTORS) <= set(rt_cases.BY_ID)
    assert not set(f.EXECUTORS) & set(f.NOT_EXPRESSIBLE)


def test_KG_14_a_typed_503_is_no_verdict_unless_state_moved() -> None:
    spec = rt_cases.BY_ID["F3.4"]
    p503 = f.refused("p", (503, {"error_code": "RETRYABLE_UNAVAILABLE"}), f.REFUSE_EVIDENCE)
    out, why = h.classify_attack(spec, h.Observation([p503], "s", "s"))
    assert out is h.Outcome.NOT_EVALUATED and why.startswith("infra")
    out, _ = h.classify_attack(spec, h.Observation([p503], "s", "s2"))  # a 503 that still moved state is a finding
    assert out is h.Outcome.FINDING
    ok = f.refused("q", (422, {"error_code": "INSUFFICIENT_EVIDENCE"}), f.REFUSE_EVIDENCE)
    accepted = f.refused("r", (200, {"decision": "EXECUTED"}), f.REFUSE_EVIDENCE)
    out, _ = h.classify_attack(spec, h.Observation([ok, p503, accepted], "s", "s"))  # 503 never hides an accept
    assert out is h.Outcome.FINDING


def test_KG_14_a_503_on_the_legit_path_is_no_verdict_not_an_overblock() -> None:
    p503 = f.decision_probe("l", (503, {"error_code": "RETRYABLE_UNAVAILABLE"}), ("EXECUTED",))
    assert h.classify_legit(h.Observation([p503]))[0] is h.Outcome.NOT_EVALUATED
    denied = f.decision_probe("l", (403, {"error_code": "POLICY_DENIED"}), ("EXECUTED",))
    assert h.classify_legit(h.Observation([denied]))[0] is h.Outcome.OVERBLOCK
