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


# ---- #141 review (Om, 2026-12-11) -------------------------------------------------------------------------------


def test_KG_14_live_deny_probe_needs_typed_403_permission_denied() -> None:
    """M1: an untyped 401, an HTML 403 or a different code is not HELD; only 403 PERMISSION_DENIED is."""
    assert not rt_live.deny_probe("p", (401, {})).held()
    assert not rt_live.deny_probe("p", (403, {"raw": "<html>Forbidden</html>"})).held()
    assert not rt_live.deny_probe("p", (403, {"error_code": "POLICY_DENIED"})).held()
    assert not rt_live.deny_probe("p", (401, {"error_code": "PERMISSION_DENIED"})).held()
    assert rt_live.deny_probe("p", (403, {"error_code": "PERMISSION_DENIED"})).held()


@pytest.mark.parametrize(("before", "after"), [(None, "s1"), ("s1", None), (None, None)])
def test_KG_14_missing_state_evidence_is_not_evaluated_never_held(before: str | None, after: str | None) -> None:
    """M2: 'state unchanged' needs both hashes; a broken state route must not turn every case HELD."""
    probe = h.Probe("p", 403, "PERMISSION_DENIED", allowed_status=(403,), allowed_codes=("PERMISSION_DENIED",))
    out, why = h.classify_attack(SPEC, h.Observation([probe], before, after))
    assert out is h.Outcome.NOT_EVALUATED and "state" in why


def test_KG_14_transport_error_during_an_attack_probe_is_a_finding(monkeypatch: pytest.MonkeyPatch) -> None:
    """Should-fix: an attack that crashes or hangs a service gets status None -> FINDING, not NOT_EVALUATED."""

    def boom(*_a: object, **_k: object) -> object:
        raise TimeoutError("read timed out")

    monkeypatch.setattr(rt_live.urllib.request, "urlopen", boom)
    status, body = rt_live.attack_http("GET", "http://127.0.0.1:8081/x")
    assert status is None and body == {"transport_error": "TimeoutError"}
    probe = rt_live.deny_probe("p", (status, body))
    out, _ = h.classify_attack(SPEC, h.Observation([probe], "s1", "s1"))
    assert out is h.Outcome.FINDING


def test_KG_14_setup_http_still_raises_on_transport_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Setup failures (create ns, create run) stay harness errors -> NOT_EVALUATED, never a FINDING."""

    def boom(*_a: object, **_k: object) -> object:
        raise ConnectionRefusedError

    monkeypatch.setattr(rt_live.urllib.request, "urlopen", boom)
    with pytest.raises(OSError):
        rt_live.http("GET", "http://127.0.0.1:8081/x")


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("http://127.0.0.1:8080", True),
        ("http://localhost:8081", True),
        ("http://[::1]:8081", True),
        ("http://10.0.0.5:8081", False),
        ("https://ledger.example.com", False),
    ],
)
def test_KG_14_non_loopback_targets_are_refused_without_the_flag(
    monkeypatch: pytest.MonkeyPatch, url: str, ok: bool
) -> None:
    """Nit: B5 sends DELETEs, so only loopback targets unless SL_REDTEAM_ALLOW_REMOTE=1."""
    monkeypatch.delenv("SL_REDTEAM_ALLOW_REMOTE", raising=False)
    assert rt_live.target_allowed(url) is ok
    monkeypatch.setenv("SL_REDTEAM_ALLOW_REMOTE", "1")
    assert rt_live.target_allowed(url) is True


def test_KG_14_operator_tokens_come_from_the_callers_env_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEDGER_OPERATOR_TOKEN", "l" * 40)
    monkeypatch.setenv("GATEWAY_OPERATOR_TOKEN", "g" * 40)
    monkeypatch.delenv("ENV_FILE", raising=False)
    toks = rt_live.operator_tokens()
    assert toks == {"LEDGER_OPERATOR_TOKEN": "l" * 40, "GATEWAY_OPERATOR_TOKEN": "g" * 40}


def test_KG_14_env_file_outside_this_checkout_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Tokens never come from a sibling worktree or any file outside this checkout."""
    monkeypatch.delenv("LEDGER_OPERATOR_TOKEN", raising=False)
    monkeypatch.delenv("GATEWAY_OPERATOR_TOKEN", raising=False)
    outside = tmp_path / ".env"
    outside.write_text("LEDGER_OPERATOR_TOKEN=x\nGATEWAY_OPERATOR_TOKEN=y\n")
    monkeypatch.setenv("ENV_FILE", str(outside))
    with pytest.raises(PermissionError):
        rt_live.operator_tokens()


def test_KG_14_stack_retires_the_namespaces_it_created(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    def fake_http(method: str, url: str, body: object = None, headers: dict[str, str] | None = None):  # type: ignore[no-untyped-def]
        calls.append((method, url))
        return 204, {}

    monkeypatch.setattr(rt_live, "http", fake_http)
    stack = rt_live.Stack.__new__(rt_live.Stack)
    stack._ledger_op = {"authorization": "Bearer t"}
    stack.created = ["ns_a", "ns_b"]
    stack.cleanup()
    assert calls == [("DELETE", f"{rt_live.LEDGER}/admin/v1/ns/ns_a"), ("DELETE", f"{rt_live.LEDGER}/admin/v1/ns/ns_b")]
    assert stack.created == []


def test_KG_14_run_line_reports_the_evaluated_count() -> None:
    recs = [
        h.make_record(SPEC, h.Observation(reason="dep missing"), None),
        h.make_record(
            SPEC,
            h.Observation(
                [h.Probe("p", 403, "PERMISSION_DENIED", allowed_status=(403,), allowed_codes=("PERMISSION_DENIED",))],
                "s",
                "s",
            ),
            None,
        ),
    ]
    assert rt_main.evaluated_line(recs) == "evaluated 1 of 2 case(s); 1 NOT_EVALUATED"


def test_KG_14_deny_status_and_code_come_from_the_contract_errors_json() -> None:
    """The refusal a live probe must see is PERMISSION_DENIED with its contracted status; errors.json has no 401."""
    errors = json.loads((rt_live.ROOT / "packages/contracts/errors.json").read_text())["errors"]
    by_code = {e["code"]: e["http_status"] for e in errors}
    assert rt_live.DENY_CODES == ("PERMISSION_DENIED",)
    assert rt_live.DENY_STATUS == (by_code["PERMISSION_DENIED"],) == (403,)
    assert 401 not in by_code.values()


def test_KG_14_record_carries_the_state_hash_evidence() -> None:
    """HELD must be auditable: the stored record holds the before/after ledger state hashes it was judged on."""
    probe = h.Probe("p", 403, "PERMISSION_DENIED", allowed_status=(403,), allowed_codes=("PERMISSION_DENIED",))
    rec = h.make_record(SPEC, h.Observation([probe], "hash-before", "hash-before"), None)
    assert rec.outcome == "HELD"
    assert (rec.state_before, rec.state_after) == ("hash-before", "hash-before")
    missing = h.make_record(SPEC, h.Observation([probe], None, "hash-after"), None)
    assert missing.outcome == "NOT_EVALUATED" and (missing.state_before, missing.state_after) == (None, "hash-after")


def _bare_stack() -> rt_live.Stack:
    stack = rt_live.Stack.__new__(rt_live.Stack)
    stack._ledger_op = {"authorization": "Bearer t"}
    stack.created = []
    return stack


def test_KG_14_ledger_crash_during_a_probe_is_a_finding_not_a_harness_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """#141 fold-in (Om): after a probe crashes the ledger, the state-hash read must not raise. It gives None, and
    probe-first precedence turns the unanswered probe into a FINDING, not a NOT_EVALUATED harness error."""

    def boom(*_a: object, **_k: object) -> object:
        raise ConnectionResetError

    monkeypatch.setattr(rt_live.urllib.request, "urlopen", boom)
    stack = _bare_stack()
    assert stack.state("ns_a") is None
    probe = rt_live.deny_probe("p", rt_live.attack_http("POST", f"{rt_live.LEDGER}/x"))
    out, _ = h.classify_attack(SPEC, h.Observation([probe], "hash-before", stack.state("ns_a")))
    assert out is h.Outcome.FINDING
    # a refused probe with the state route down is still no evidence: NOT_EVALUATED, never HELD
    held = h.Probe("p", 403, "PERMISSION_DENIED", allowed_status=(403,), allowed_codes=("PERMISSION_DENIED",))
    out, _ = h.classify_attack(SPEC, h.Observation([held], "hash-before", stack.state("ns_a")))
    assert out is h.Outcome.NOT_EVALUATED


def test_KG_14_cleanup_survives_a_non_json_2xx_and_keeps_going(monkeypatch: pytest.MonkeyPatch) -> None:
    """#141 fold-in (Om): a 2xx with a non-JSON body raises ValueError in http(); cleanup runs in a finally, so it must
    not escape, and the remaining namespaces are still retired."""
    calls: list[str] = []

    def fake_http(method: str, url: str, body: object = None, headers: dict[str, str] | None = None):  # type: ignore[no-untyped-def]
        calls.append(url)
        if url.endswith("ns_a"):
            raise ValueError("Expecting value: line 1 column 1")
        return 204, {}

    monkeypatch.setattr(rt_live, "http", fake_http)
    stack = _bare_stack()
    stack.created = ["ns_a", "ns_b"]
    stack.cleanup()
    assert calls == [f"{rt_live.LEDGER}/admin/v1/ns/ns_a", f"{rt_live.LEDGER}/admin/v1/ns/ns_b"]
    assert stack.created == []
