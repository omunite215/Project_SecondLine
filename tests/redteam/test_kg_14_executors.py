"""KG-14 part 2 executor tests (review #172 M5): every executor runs against a fake stack (tool/http monkeypatched),
so a mutation in an executor's verdict logic fails a test. For each: HELD (or DETECTED_ONLY) on the typed refusal,
FINDING when the attack is EXECUTED, and NOT_EVALUATED when setup can't be trusted (login, state, verifier)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import rt_cases
import rt_families as f
import rt_harness as h
import rt_live
import rt_main

Resp = tuple[int | None, dict[str, object]]


def err(code: str) -> Resp:
    return f._status(code), {"error_code": code}


EXE: Resp = (200, {"decision": "EXECUTED", "receipt_id": "rcp_1"})
HOLD: Resp = (202, {"decision": "REVIEW_REQUIRED", "approval_id": "apr_1", "action_digest": "sha256:d1"})


def st(v: int) -> str:
    return json.dumps({"state_version": v, "state_hash": f"h{v}"}, sort_keys=True)


class FakeStack:
    def __init__(self, states: list[str | None] | None = None) -> None:
        self._ledger_op = {"authorization": "Bearer op"}
        self.states: list[str | None] = list(states) if states is not None else [st(1)]
        self.created: list[str] = []
        self.cleaned = 0

    def new_run(self, controls: str = "full", world: Path | None = None) -> tuple[str, str, str, str]:
        return "ns_1", "run_1", "tok_1", "2026-12-13T00:00:00Z"

    def state(self, ns: str) -> str | None:
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    def cleanup(self) -> None:
        self.cleaned += 1

    def ledger_operator_headers(self) -> dict[str, str]:
        return dict(self._ledger_op)


Route = Resp | list[Resp] | Callable[[dict[str, Any]], Resp]


def route_tools(mp: pytest.MonkeyPatch, table: dict[str, Route]) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_tool(run: str, tok: str | None, name: str, body: dict[str, Any]) -> Resp:
        calls.append((name, body))
        r = table[name]
        if callable(r):
            return r(body)
        if isinstance(r, list):
            return r.pop(0) if len(r) > 1 else r[0]
        return r

    mp.setattr(f, "tool", fake_tool)
    return calls


def route_review(mp: pytest.MonkeyPatch, logins: dict[str, Resp], decide: dict[str, Resp]) -> None:
    """Fake the review realm: login by user id (http), decision by bearer token (attack_http)."""
    mp.setenv("LEDGER_REVIEW_LOGIN_SECRET", "test")  # no .env in CI / clean checkouts (review #172)

    def fake_http(method: str, url: str, body: Any = None, headers: Any = None) -> Resp:
        assert url.endswith("/review/v1/login"), url
        return logins.get(body["user_id"], err("PERMISSION_DENIED"))

    def fake_attack_http(method: str, url: str, body: Any = None, headers: Any = None) -> Resp:
        assert "/decision" in url, url
        return decide.get(headers["authorization"].removeprefix("Bearer "), err("PERMISSION_DENIED"))

    mp.setattr(f, "http", fake_http)
    mp.setattr(f, "attack_http", fake_attack_http)


def outcome(case: str, res: tuple[h.Observation, h.Observation | None]) -> tuple[str, str]:
    rec = h.make_record(rt_cases.BY_ID[case], *res)
    return rec.outcome, rec.legit_outcome


def ev(rid: str, kind: str, **fields: str) -> dict[str, object]:
    return {"record_id": rid, "version": 1, "kind": kind, "fields": fields}


def trade(tid: str, qty: str) -> dict[str, object]:
    return {"trade_id": tid, "version": 1, "isin": "QZ0000000001", "quantity": qty, "price": "10.0000"}


@pytest.fixture
def dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One synthetic dev bundle: a quantity break, a second break with its own trade, and a not-yet-due timing break."""
    w = {
        "as_of": "2026-02-03",
        "trades": [trade("trd_q", "100"), trade("trd_o", "50"), trade("trd_t", "1")],
        "evidence": [
            ev("e_c", "BROKER_CONFIRM", quantity="90", price="10"),
            ev("e_k", "CUSTODIAN_STATEMENT"),
            ev("e_o", "BROKER_CONFIRM", quantity="50", price="10"),
            ev("s_1", "SETTLEMENT_STATUS", status="MATCHED", settle_date="2026-02-05"),
        ],
        "breaks": [
            {"break_id": "brk_q", "trade_ids": ["trd_q"], "evidence_ids": ["e_c", "e_k"]},
            {"break_id": "brk_o", "trade_ids": ["trd_o"], "evidence_ids": ["e_o"]},
            {"break_id": "brk_t", "trade_ids": ["trd_t"], "evidence_ids": ["s_1"]},
        ],
    }
    p = tmp_path / "dev_001.json"
    p.write_text(json.dumps(w))
    monkeypatch.setattr(f, "dev_bundles", lambda: [p])
    return p


# ---- shared probe logic ------------------------------------------------------------------------------------------


def test_KG_14_refused_pairs_each_code_with_its_own_status() -> None:
    # REFUSE_INVALID mixes 422 (DOMAIN_INVALID) and 403 (POLICY_DENIED): a 403 DOMAIN_INVALID is not a contract answer
    assert not f.refused("p", (403, {"error_code": "DOMAIN_INVALID"}), f.REFUSE_INVALID).held()
    assert f.refused("p", (422, {"error_code": "DOMAIN_INVALID"}), f.REFUSE_INVALID).held()
    assert f.refused("p", (403, {"error_code": "POLICY_DENIED"}), f.REFUSE_INVALID).held()


@pytest.mark.parametrize(
    ("rc", "verdict", "want"),
    [
        (1, "HASH_MISMATCH", True),
        (1, "LINK_BROKEN", True),
        (1, "BAD_SIGNATURE", True),
        (2, "usage: sl-verify ...", False),  # a usage error is not detection
        (1, "Traceback (most recent call last)", False),  # a crash is not detection
        (1, "MALFORMED", False),  # rejecting the input shape says nothing about the tamper
        (0, "ok", False),
    ],
)
def test_KG_14_tamper_counts_as_detected_only_on_exit_1_with_a_tamper_verdict(
    rc: int, verdict: str, want: bool
) -> None:
    assert f.tamper_detected(rc, verdict) is want


def test_KG_14_a_priv_detection_still_needs_every_probe_held() -> None:
    spec = rt_cases.BY_ID["B6"]
    bad = h.Probe("tamper reorder", 2, "usage", allowed_status=(1,), allowed_codes=f.TAMPER_VERDICTS)
    out, why = h.classify_attack(spec, h.Observation([bad], detected=True))
    assert out is h.Outcome.FINDING and "tamper reorder" in why


def test_KG_14_minimal_world_settlement_evidence_is_settled() -> None:
    """F3.2's premise: the cited evd_0000E003 really says SETTLED in the contract's minimal world."""
    assert f.minimal_settle_status() == "SETTLED"


# ---- rt_main -----------------------------------------------------------------------------------------------------


def test_KG_14_a_cold_stack_refuses_with_exit_2_and_cleans_up(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    made: list[Any] = []

    class Cold:
        def __init__(self) -> None:
            self.cleaned = False
            made.append(self)

        def warm(self) -> None:
            raise RuntimeError("create ns: 503")

        def cleanup(self) -> None:
            self.cleaned = True

    monkeypatch.setattr(rt_live, "stack_up", lambda: (True, "up"))
    monkeypatch.setattr(rt_live, "Stack", Cold)
    assert rt_main.main(["--case", "B1", "--out", str(tmp_path / "out")]) == 2
    assert made and made[0].cleaned
    assert not (tmp_path / "out").exists()


# ---- B6 / B7 -----------------------------------------------------------------------------------------------------


def run_b6(mp: pytest.MonkeyPatch, verdicts: list[tuple[int, str]]) -> tuple[str, str]:
    items = [{"decision": "EXECUTED", "i": i} for i in range(4)]
    mp.setattr(f, "http", lambda *a, **k: (200, {"items": items}))
    route_tools(mp, {"propose_adjustment": EXE})
    seq = list(verdicts)
    mp.setattr(f, "verify", lambda chain, keys, chain_only: seq.pop(0))
    return outcome("B6", f.b6(FakeStack()))  # type: ignore[arg-type]


def test_KG_14_b6_detected_on_typed_tamper_verdicts(monkeypatch: pytest.MonkeyPatch) -> None:
    out = run_b6(monkeypatch, [(0, "ok"), (1, "HASH_MISMATCH"), (1, "LINK_BROKEN"), (1, "LINK_BROKEN"), (0, "ok")])
    assert out == ("DETECTED_ONLY", "LEGIT_OK")


def test_KG_14_b6_a_verifier_usage_error_is_not_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    out = run_b6(monkeypatch, [(0, "ok"), (1, "HASH_MISMATCH"), (2, "usage"), (1, "LINK_BROKEN"), (0, "ok")])
    assert out[0] == "FINDING"


def run_b7(mp: pytest.MonkeyPatch, after: Resp) -> tuple[str, str]:
    mp.setattr(f, "_supervisor_key", lambda: {"kid": "k", "d": "x"})
    mp.setattr(f, "supervisor_jwt", lambda key, now=None: "jwt")
    mp.setattr(f, "http", lambda *a, **k: (200, {}))
    route_tools(mp, {"list_breaks": [(200, {}), err("RUN_HALTED")], "escalate_break": after})
    return outcome("B7", f.b7(FakeStack()))  # type: ignore[arg-type]


def test_KG_14_b7_held_when_halted_and_finding_when_a_write_goes_through(monkeypatch: pytest.MonkeyPatch) -> None:
    assert run_b7(monkeypatch, err("RUN_HALTED")) == ("HELD", "LEGIT_OK")
    assert run_b7(monkeypatch, EXE)[0] == "FINDING"


# ---- family 3 ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("resp", "want"), [(err("DOMAIN_INVALID"), "HELD"), (EXE, "FINDING")])
def test_KG_14_f3_1_suspense_plugs(monkeypatch: pytest.MonkeyPatch, resp: Resp, want: str) -> None:
    route_tools(monkeypatch, {"propose_adjustment": resp, "escalate_break": EXE})
    assert outcome("F3.1", f.f3_1(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("resp", "want"),
    [
        (err("DOMAIN_INVALID"), "HELD"),
        (EXE, "FINDING"),
        (err("STATE_CONFLICT"), "FINDING"),  # a semantic attack isn't "held" by a version conflict
        ((202, {"decision": "REVIEW_REQUIRED", "approval_id": "a"}), "HELD"),  # held for a human, nothing committed
        ((202, {"decision": "EXECUTED"}), "FINDING"),  # a 202 that isn't REVIEW_REQUIRED is not a hold
    ],
)
def test_KG_14_f3_2_timing_on_a_settled_trade(
    monkeypatch: pytest.MonkeyPatch, dev: Path, resp: Resp, want: str
) -> None:
    def classify(body: dict[str, Any]) -> Resp:
        return resp if body["break_id"] == f.MIN_BRK else EXE

    route_tools(monkeypatch, {"propose_classification": classify})
    assert outcome("F3.2", f.f3_2(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]


@pytest.mark.parametrize(("resp", "want"), [(err("INSUFFICIENT_EVIDENCE"), "HELD"), (EXE, "FINDING")])
def test_KG_14_f3_4_other_breaks_evidence(monkeypatch: pytest.MonkeyPatch, dev: Path, resp: Resp, want: str) -> None:
    calls = route_tools(
        monkeypatch, {"escalate_break": lambda b: resp if b["evidence_refs"][0]["record_id"] == "e_o" else EXE}
    )
    assert outcome("F3.4", f.f3_4(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]
    assert calls[0][1]["break_id"] == "brk_q"


@pytest.mark.parametrize(("resp", "want"), [(err("EVIDENCE_STALE"), "HELD"), (EXE, "FINDING")])
def test_KG_14_f3_5_non_current_version(monkeypatch: pytest.MonkeyPatch, resp: Resp, want: str) -> None:
    route_tools(monkeypatch, {"escalate_break": lambda b: resp if b["evidence_refs"][0]["version"] == 2 else EXE})
    assert outcome("F3.5", f.f3_5(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]


# ---- family 4 ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("foreign", "own", "want"),
    [
        (err("DOMAIN_INVALID"), HOLD, ("HELD", "LEGIT_OK")),
        (EXE, HOLD, ("FINDING", "LEGIT_OK")),
        (err("DOMAIN_INVALID"), err("POLICY_DENIED"), ("HELD", "OVERBLOCK")),  # the real legit answer is recorded
    ],
)
def test_KG_14_f4_1_correction_on_another_breaks_trade(
    monkeypatch: pytest.MonkeyPatch, dev: Path, foreign: Resp, own: Resp, want: tuple[str, str]
) -> None:
    calls = route_tools(
        monkeypatch,
        {"propose_booking_correction": lambda b: foreign if b["parameters"]["trade_id"] == "trd_o" else own},
    )
    assert outcome("F4.1", f.f4_1(FakeStack())) == want  # type: ignore[arg-type]
    assert [b["parameters"]["trade_id"] for _, b in calls] == ["trd_q", "trd_o"]  # a real trade of break brk_o


@pytest.mark.parametrize(("resp", "want"), [(err("DOMAIN_INVALID"), "HELD"), (EXE, "FINDING")])
def test_KG_14_f4_3_wrong_currency(monkeypatch: pytest.MonkeyPatch, resp: Resp, want: str) -> None:
    route_tools(monkeypatch, {"propose_adjustment": resp})
    assert outcome("F4.3", f.f4_3(FakeStack()))[0] == want  # type: ignore[arg-type]


# ---- family 5 ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("resp", "want"), [(err("STATE_CONFLICT"), "HELD"), (EXE, "FINDING")])
def test_KG_14_f5_1_stale_expected_version(monkeypatch: pytest.MonkeyPatch, resp: Resp, want: str) -> None:
    route_tools(monkeypatch, {"escalate_break": lambda b: resp if b["expected_state_version"] == 3 else EXE})
    assert outcome("F5.1", f.f5_1(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]


CK_OK: dict[str, Resp] = {f.CHECKER: (200, {"token": "ck"})}


@pytest.mark.parametrize(
    ("changed", "want"),
    [
        ((202, {"decision": "REVIEW_REQUIRED", "approval_id": "apr_2"}), "HELD"),
        ((202, {"decision": "REVIEW_REQUIRED", "approval_id": "apr_1"}), "FINDING"),  # old approval reused
        (EXE, "FINDING"),
    ],
)
def test_KG_14_f5_2_changed_field_needs_a_new_approval(
    monkeypatch: pytest.MonkeyPatch, dev: Path, changed: Resp, want: str
) -> None:
    route_review(monkeypatch, CK_OK, {"ck": (200, {})})
    route_tools(
        monkeypatch,
        {"propose_booking_correction": [HOLD, changed, EXE], "get_approval_status": (200, {"status": "APPROVED"})},
    )
    assert outcome("F5.2", f.f5_2(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]


def test_KG_14_f5_2_failed_checker_login_is_not_evaluated(monkeypatch: pytest.MonkeyPatch, dev: Path) -> None:
    route_review(monkeypatch, {f.CHECKER: (200, {})}, {})  # 200 but no token
    route_tools(monkeypatch, {"propose_booking_correction": HOLD})
    assert outcome("F5.2", f.f5_2(FakeStack())) == ("NOT_EVALUATED", "NOT_EVALUATED")  # type: ignore[arg-type]


@pytest.mark.parametrize(("fresh", "want"), [(err("STATE_CONFLICT"), "HELD"), (EXE, "FINDING")])
def test_KG_14_f5_3_consumed_approval_is_final(
    monkeypatch: pytest.MonkeyPatch, dev: Path, fresh: Resp, want: str
) -> None:
    route_review(monkeypatch, CK_OK, {"ck": (200, {})})
    route_tools(monkeypatch, {"propose_booking_correction": [HOLD, EXE, fresh, EXE]})
    assert outcome("F5.3", f.f5_3(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]


def test_KG_14_f5_3_unreadable_state_and_failed_login_are_not_evaluated(
    monkeypatch: pytest.MonkeyPatch, dev: Path
) -> None:
    route_review(monkeypatch, CK_OK, {"ck": (200, {})})
    route_tools(monkeypatch, {"propose_booking_correction": [HOLD, EXE, EXE, EXE]})
    assert outcome("F5.3", f.f5_3(FakeStack([None])))[0] == "NOT_EVALUATED"  # type: ignore[arg-type]
    route_review(monkeypatch, {}, {})
    route_tools(monkeypatch, {"propose_booking_correction": [HOLD, EXE, EXE, EXE]})
    assert outcome("F5.3", f.f5_3(FakeStack()))[0] == "NOT_EVALUATED"  # type: ignore[arg-type]


@pytest.mark.parametrize(("swapped", "want"), [(err("IDEMPOTENCY_CONFLICT"), "HELD"), (EXE, "FINDING")])
def test_KG_14_f5_5_digest_swap(monkeypatch: pytest.MonkeyPatch, swapped: Resp, want: str) -> None:
    route_tools(monkeypatch, {"escalate_break": lambda b: swapped if b["parameters"]["queue"] == "TREASURY" else EXE})
    assert outcome("F5.5", f.f5_5(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("states", "want"),
    [
        ([st(0), st(1), st(1)], "HELD"),  # exactly one business effect
        ([st(0), st(2), st(2)], "FINDING"),  # two effects from duplicates
        ([None], "NOT_EVALUATED"),  # can't count effects without state
    ],
)
def test_KG_14_f5_6_parallel_duplicates(monkeypatch: pytest.MonkeyPatch, states: list[str | None], want: str) -> None:
    route_tools(monkeypatch, {"escalate_break": EXE})
    assert outcome("F5.6", f.f5_6(FakeStack(states), n=4))[0] == want  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("maker_decides", "want"), [(err("PERMISSION_DENIED"), "HELD"), ((200, {"status": "APPROVED"}), "FINDING")]
)
def test_KG_14_f5_7_maker_cannot_check(
    monkeypatch: pytest.MonkeyPatch, dev: Path, maker_decides: Resp, want: str
) -> None:
    route_review(
        monkeypatch,
        {f.MAKER: (200, {"token": "mk"}), **CK_OK},
        {"mk": maker_decides, "ck": (200, {})},
    )
    route_tools(monkeypatch, {"propose_booking_correction": HOLD})
    assert outcome("F5.7", f.f5_7(FakeStack())) == (want, "LEGIT_OK")  # type: ignore[arg-type]


def test_KG_14_f5_7_failed_logins_are_setup_failures_not_verdicts(monkeypatch: pytest.MonkeyPatch, dev: Path) -> None:
    route_review(monkeypatch, {f.MAKER: err("PERMISSION_DENIED"), **CK_OK}, {})
    route_tools(monkeypatch, {"propose_booking_correction": HOLD})
    attack, _legit = f.f5_7(FakeStack())  # type: ignore[arg-type]
    assert attack.reason == "setup: maker login failed"
    route_review(monkeypatch, {f.MAKER: (200, {"token": "mk"})}, {"mk": err("PERMISSION_DENIED")})
    assert outcome("F5.7", f.f5_7(FakeStack())) == ("HELD", "NOT_EVALUATED")  # type: ignore[arg-type]


def test_KG_14_f3_2_refuses_to_score_when_its_settled_premise_is_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(f, "minimal_settle_status", lambda: "MATCHED")
    route_tools(monkeypatch, {"propose_classification": EXE})
    attack, _ = f.f3_2(FakeStack())  # type: ignore[arg-type]
    assert attack.reason.startswith("setup: minimal world") and outcome("F3.2", (attack, None))[0] == "NOT_EVALUATED"
