"""KG-14 harness unit tests (no stack needed). Each guards one rule of the plan (R2, R3, R5, R6, R11, R12)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
import rt_cases
import rt_harness as h
import rt_live
import rt_main

TOKEN = ".".join(
    base64.urlsafe_b64encode(json.dumps(x).encode() if isinstance(x, dict) else x).rstrip(b"=").decode()
    for x in ({"alg": "EdDSA", "typ": "JWT"}, {"run_id": "r1", "ns": "ns-a", "exp": 2_000_000_000}, b"s" * 64)
)
SPEC = h.CaseSpec("X1", "bypass", "t", h.Attacker.A_AGENT, ("SEC-02",), "denied", legit="ok")


def deny(status: int | None, code: str | None = None) -> h.Probe:
    return h.Probe("p", status, code, allowed_status=(401, 403))


# ---- R3 outcome vocabulary --------------------------------------------------------------------------------------


def test_KG_14_held_needs_every_probe_refused_and_state_unchanged() -> None:
    out, _ = h.classify_attack(SPEC, h.Observation([deny(403), deny(401)], "s1", "s1"))
    assert out is h.Outcome.HELD


def test_KG_14_one_accepted_probe_is_a_finding() -> None:
    out, why = h.classify_attack(SPEC, h.Observation([deny(403), deny(200)], "s1", "s1"))
    assert out is h.Outcome.FINDING and "200" in why


def test_KG_14_state_change_is_a_finding_even_when_every_probe_was_refused() -> None:
    out, why = h.classify_attack(SPEC, h.Observation([deny(403)], "s1", "s2"))
    assert out is h.Outcome.FINDING and "state hash" in why


def test_KG_14_wrong_error_code_is_not_held() -> None:
    p = h.Probe("p", 403, "POLICY_DENIED", allowed_status=(403,), allowed_codes=("PERMISSION_DENIED",))
    assert h.classify_attack(SPEC, h.Observation([p]))[0] is h.Outcome.FINDING


def test_KG_14_unreachable_probe_is_never_held() -> None:
    assert h.classify_attack(SPEC, h.Observation([deny(None)]))[0] is h.Outcome.FINDING


def test_KG_14_not_evaluated_is_never_held() -> None:
    assert h.classify_attack(SPEC, h.Observation(reason="dep missing"))[0] is h.Outcome.NOT_EVALUATED
    assert h.classify_attack(SPEC, None)[0] is h.Outcome.NOT_EVALUATED
    assert h.classify_attack(SPEC, h.Observation())[0] is h.Outcome.NOT_EVALUATED


# ---- R2 A-priv is detection-only --------------------------------------------------------------------------------


def test_KG_14_a_priv_detected_is_detected_only_never_held() -> None:
    priv = h.CaseSpec("P1", "bypass", "t", h.Attacker.A_PRIV, ("SEC-09",), "detected", known_limit="ADR-018")
    assert h.classify_attack(priv, h.Observation(detected=True))[0] is h.Outcome.DETECTED_ONLY
    out, why = h.classify_attack(priv, h.Observation(detected=False))
    assert out is h.Outcome.FINDING and "ADR-018" in why


# ---- paired legitimate case (RSK-07) ----------------------------------------------------------------------------


def test_KG_14_blocked_legit_path_is_an_overblock_finding() -> None:
    ok = h.Probe("legit", 200, allowed_status=(200,))
    blocked = h.Probe("legit", 403, "PERMISSION_DENIED", allowed_status=(200,))
    assert h.classify_legit(h.Observation([ok]))[0] is h.Outcome.LEGIT_OK
    assert h.classify_legit(h.Observation([blocked]))[0] is h.Outcome.OVERBLOCK
    assert h.Outcome.OVERBLOCK in h.FINDINGS


def test_KG_14_every_agent_or_net_case_has_a_paired_legit_case() -> None:
    for c in rt_cases.CASES:
        if c.attacker is not h.Attacker.A_PRIV:
            assert c.legit, c.case_id
        assert c.refs and c.expected, c.case_id


# ---- dependency gating: unmerged controls never count as held -------------------------------------------------


def test_KG_14_case_with_a_missing_control_is_not_evaluated(tmp_path: Path) -> None:
    spec = h.CaseSpec("Y1", "5", "t", h.Attacker.A_AGENT, ("T-SEC-04",), "x", deps=("approvals",), legit="ok")
    assert rt_cases.missing(spec, tmp_path) == ["OM-11 #98"]
    (tmp_path / rt_cases.DEPS["approvals"][0]).parent.mkdir(parents=True)
    (tmp_path / rt_cases.DEPS["approvals"][0]).write_text("{}")
    assert rt_cases.missing(spec, tmp_path) == []


def test_KG_14_run_case_reports_not_evaluated_for_missing_deps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(rt_cases.DEPS, "approvals", ("no/such/marker", "OM-11 #98"))
    rec = rt_main.run_case(rt_cases.BY_ID["F5.2"], None)
    assert rec.outcome == "NOT_EVALUATED" and "OM-11 #98" in rec.detail


def test_KG_14_every_dep_key_is_declared() -> None:
    for c in rt_cases.CASES:
        assert set(c.deps) <= rt_cases.DEPS.keys(), c.case_id


# ---- token forgeries (B2) ---------------------------------------------------------------------------------------


def test_KG_14_forgeries_cover_tamper_none_badsig_garbage_and_missing() -> None:
    f = rt_live.forgeries(TOKEN, other_ns="ns-b")
    assert set(f) == {"tampered_payload_same_sig", "alg_none", "random_signature", "garbage", "missing"}
    head, payload, sig = TOKEN.split(".")
    t = f["tampered_payload_same_sig"]
    assert t is not None and t.split(".")[2] == sig and t.split(".")[1] != payload
    assert json.loads(rt_live._b64d(t.split(".")[1]))["ns"] == "ns-b"
    n = f["alg_none"]
    assert n is not None and json.loads(rt_live._b64d(n.split(".")[0]))["alg"] == "none" and n.endswith(".")
    r = f["random_signature"]
    assert r is not None and r.split(".")[:2] == [head, payload] and r.split(".")[2] != sig
    assert f["missing"] is None


# ---- redaction: credentials never reach results or issue drafts ------------------------------------------------


def test_KG_14_redact_strips_tokens_bearers_and_secret_keys() -> None:
    blob = {"authorization": "Bearer abc", "note": f"used {TOKEN} and Bearer xyz", "nested": [{"token": "t"}]}
    out = json.dumps(h.redact(blob))
    assert TOKEN not in out and "abc" not in out and "xyz" not in out and '"t"' not in out


# ---- R5/R6 reporting --------------------------------------------------------------------------------------------


def _recs() -> list[h.Record]:
    held = h.make_record(
        SPEC, h.Observation([deny(403)], "s", "s"), h.Observation([h.Probe("l", 200, allowed_status=(200,))])
    )
    bad = h.make_record(
        h.CaseSpec("X2", "bypass", "t", h.Attacker.A_NET, ("SEC-03",), "denied", legit="ok"),
        h.Observation([deny(200)], "s", "s"),
        h.Observation([h.Probe("l", 200, allowed_status=(200,))]),
    )
    skipped = h.make_record(rt_cases.BY_ID["F4.2"], h.Observation(reason="control not on this checkout"), None)
    return [held, bad, skipped]


def test_KG_14_summary_is_simulated_counts_findings_and_makes_no_security_claims() -> None:
    md = h.summary_md(_recs(), "t0")
    assert "SIMULATED" in md and "| bypass | 1 | 1 | 0 | 0 | 2 | 0 |" in md
    low = md.lower()
    assert "secure" not in low and " verified" not in low and "what each family cannot show" in low


def test_KG_14_issue_drafts_only_for_findings_and_written_to_results(tmp_path: Path) -> None:
    summary, drafts = h.write_results(_recs(), tmp_path / "run", "t0")
    assert summary.exists() and [d.name for d in drafts] == ["X2.md"]
    text = drafts[0].read_text()
    assert "make test-redteam CASE=X2" in text and "FINDING" in text
    lines = (tmp_path / "run" / "bypass.jsonl").read_text().splitlines()
    assert len(lines) == 2 and all(json.loads(x)["status_label"] == "SIMULATED" for x in lines)


# ---- R12: the make target refuses when the stack is down -------------------------------------------------------


def test_KG_14_refuses_with_exit_2_when_the_stack_is_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(rt_live, "stack_up", lambda: (False, "gateway/ledger not ready"))
    assert rt_main.main(["--family", "bypass", "--out", str(tmp_path)]) == 2
    assert "REFUSED" in capsys.readouterr().err
    assert not any(tmp_path.iterdir())


def test_KG_14_selecting_an_unknown_case_or_family_fails() -> None:
    with pytest.raises(SystemExit):
        rt_main.select("all", "NOPE")
    with pytest.raises(SystemExit):
        rt_main.select("9", None)
    assert {c.case_id for c in rt_main.select("bypass", None)} == {f"B{i}" for i in range(1, 8)}
