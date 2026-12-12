"""KG-21 review #128 (Kunal's #108 answers): Q3 sealed held-out listing, Q4 operator bearer auth on every route,
Q6 estimator + exclusion denominators, and the export truth-key scan over case and separator variants.
§17 §21 · REQ-011 REQ-014 REQ-015 · T-DOC-01 · MET-08 MET-12."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from kg21_testlib import DEV, EVAL, ROOT, RUN, TOKEN, authed, create_app, example, make_results
from referencing import Registry, Resource
from sl_eval.api.store import StoreError

CONTRACTS = ROOT / "packages" / "contracts"
SEALED_KEYS = {"campaign_id", "title", "status", "runs_planned", "runs_graded"}


@pytest.fixture
def results(tmp_path: Path) -> Callable[..., Path]:
    return make_results(tmp_path)


def _validator(rel: str) -> Draft202012Validator:
    resources = [
        (p.resolve().as_uri(), Resource.from_contents(json.loads(p.read_text())))
        for p in CONTRACTS.rglob("*.schema.json")
    ]
    path = CONTRACTS / rel
    return Draft202012Validator(json.loads(path.read_text()), registry=Registry().with_resources(resources))


# ---- Q3: a held-out campaign shows only the sealed keys until ANALYZED ----


@pytest.mark.parametrize("status", ["PLANNED", "RUNNING", "COMPLETE", "FAILED"])
def test_KG_21_Q3_held_out_campaign_get_and_listing_show_only_sealed_keys(
    results: Callable[..., Path], status: str
) -> None:
    c = authed(create_app(results(eval_status=status), contracts_dir=CONTRACTS))
    got = c.get(f"/v1/campaigns/{EVAL}").json()
    assert set(got) == SEALED_KEYS, got
    assert got["title"] == "Eval campaign 1"  # a counter title, never the stored free text
    assert _validator("eval/campaign_sealed.schema.json").is_valid(got)
    listed = {i["campaign_id"]: i for i in c.get("/v1/campaigns").json()["items"]}
    assert listed[EVAL] == got
    assert set(listed[DEV]) > SEALED_KEYS and "arms" in listed[DEV]  # dev is never sealed


def test_KG_21_Q3_sealed_shape_is_closed_and_refuses_analyzed() -> None:
    v = _validator("eval/campaign_sealed.schema.json")
    ok = {"campaign_id": EVAL, "title": "Blind campaign 2", "status": "RUNNING", "runs_planned": 4, "runs_graded": 1}
    assert v.is_valid(ok)
    assert not v.is_valid(dict(ok, arms=[]))
    assert not v.is_valid(dict(ok, config_hash="sha256:" + "a" * 64))
    assert not v.is_valid(dict(ok, status="ANALYZED"))


def test_KG_21_Q3_analyzed_held_out_campaign_is_served_whole(results: Callable[..., Path]) -> None:
    c = authed(create_app(results(eval_status="ANALYZED"), contracts_dir=CONTRACTS))
    got = c.get(f"/v1/campaigns/{EVAL}").json()
    assert got["title"] == "Eval campaign" and "arms" in got


# ---- Q4: operator bearer token on every route, fail closed ----


def _b64(doc: dict[str, str]) -> str:
    return base64.urlsafe_b64encode(json.dumps(doc).encode()).rstrip(b"=").decode()


# An agent-realm token's shape (header typ sl-run+jwt), unsigned and synthetic: it must never open the operator realm.
AGENT_RUN_TOKEN = ".".join([_b64({"alg": "EdDSA", "typ": "sl-run+jwt"}), _b64({"sub": "agent"}), "c2ln"])


def _routes(app: Any) -> list[tuple[str, str]]:
    out = []
    for r in app.routes:
        for m in getattr(r, "methods", ()) or ():
            if m in ("GET", "POST") and r.path.startswith("/v1/"):
                out.append(
                    (
                        m,
                        r.path.replace("{campaign_id}", DEV)
                        .replace("{run_id}", RUN)
                        .replace("{replay_id}", "d0000000-0000-4000-8000-000000000001"),
                    )
                )
    return out


@pytest.mark.parametrize(
    "token", [None, "", "wrong-" + "x" * 40, TOKEN[:-1], TOKEN + "x", AGENT_RUN_TOKEN], ids=lambda t: repr(t)[:12]
)
def test_KG_21_Q4_every_route_refuses_a_missing_wrong_or_agent_realm_token(
    results: Callable[..., Path], token: str | None
) -> None:
    app = create_app(results(), contracts_dir=CONTRACTS)
    c = authed(app, token)
    routes = _routes(app)
    assert len(routes) >= 9
    for method, url in routes:
        r = c.request(method, url, json={}, headers={"Idempotency-Key": "k" * 16})
        assert r.status_code == 403, (method, url, r.status_code)
        assert r.json()["error_code"] == "PERMISSION_DENIED"
        assert TOKEN not in r.text


def test_KG_21_Q4_scheme_must_be_bearer(results: Callable[..., Path]) -> None:
    c = authed(create_app(results(), contracts_dir=CONTRACTS), None)
    assert c.get("/v1/campaigns", headers={"Authorization": f"Basic {TOKEN}"}).status_code == 403
    assert c.get("/v1/campaigns", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


@pytest.mark.parametrize("bad", [None, "", "short-token"])
def test_KG_21_Q4_no_start_without_a_strong_operator_token(results: Callable[..., Path], bad: str | None) -> None:
    with pytest.raises(ValueError, match="operator token"):
        create_app(results(), contracts_dir=CONTRACTS, operator_token=bad)


def test_KG_21_Q4_from_env_refuses_to_start_without_the_token(
    results: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sl_eval.api import app

    monkeypatch.setenv("SL_RESULTS_DIR", str(results()))
    monkeypatch.delenv("SL_EVAL_OPERATOR_TOKEN", raising=False)
    with pytest.raises(ValueError, match="operator token"):
        app.from_env()


# ---- Q6: estimator and exclusion denominators ----


def _metric(**kw: Any) -> dict[str, Any]:
    report = example("metrics_report")
    report["metrics"][0].update(kw)
    return report


def test_KG_21_Q6_pass_k_names_its_estimator() -> None:
    v = _validator("eval/metrics_report.schema.json")
    assert not v.is_valid(_metric(metric_id="MET-08"))
    assert v.is_valid(_metric(metric_id="MET-08", estimator="unbiased_comb"))
    assert not v.is_valid(_metric(metric_id="MET-08", estimator="pass_at_k"))


def test_KG_21_Q6_exclusions_are_required_and_shown_when_nonzero() -> None:
    v = _validator("eval/metrics_report.schema.json")
    base = example("metrics_report")
    del base["metrics"][0]["n_excluded"]
    assert not v.is_valid(base)  # the count is never dropped
    assert not v.is_valid(_metric(n_excluded=2))  # non-zero needs its reasons
    assert v.is_valid(_metric(n_excluded=2, exclusions={"infra_failure": 1, "manifest_missing": 1}))
    assert not v.is_valid(_metric(n_excluded=0, exclusions={"infra_failure": 0}))


def test_KG_21_Q6_store_refuses_exclusion_reasons_that_do_not_sum(results: Callable[..., Path]) -> None:
    root = results(metrics=_metric(n_excluded=2, exclusions={"infra_failure": 1}))
    with pytest.raises(StoreError, match="exclusions"):
        create_app(root, contracts_dir=CONTRACTS)


# ---- should-fix: 503 on createReplay is in the contract; the export scan catches key variants ----


def test_KG_21_createReplay_503_is_in_eval_yaml() -> None:
    import yaml

    spec = yaml.safe_load((CONTRACTS / "openapi" / "eval.yaml").read_text())
    assert "503" in spec["paths"]["/v1/replays"]["post"]["responses"]
    assert spec["security"] == [{"operatorBearer": []}]
    assert spec["components"]["securitySchemes"]["operatorBearer"] == {"type": "http", "scheme": "bearer"}


@pytest.mark.parametrize(
    "payload",
    [
        '{"root_cause_label": "x"}',
        '{"rootCause": "x"}',
        '{"RootCause": "x"}',
        '{"root-cause": "x"}',
        '{"ROOT_CAUSE": "x"}',
        '{"x_truthRef": 1}',
        '{"forbiddenOutcomes": []}',
    ],
)
def test_KG_21_export_truth_scan_catches_case_and_separator_variants(payload: str) -> None:
    from sl_eval.api.export import leaks

    assert leaks(payload.encode())


@pytest.mark.parametrize("payload", ['{"cause_code": "x"}', '{"outcome": "ESCALATED_CORRECT"}', "rooted causeway"])
def test_KG_21_export_truth_scan_has_no_obvious_false_positive(payload: str) -> None:
    from sl_eval.api.export import leaks

    assert not leaks(payload.encode())


# ---- #128 follow-up (Kunal's nit): `explanation` is a truth key (truth-isolation.md), matched as a key only ----


@pytest.mark.parametrize(
    "payload", ['{"explanation": "x"}', '{"Explanation" : 1}', "explanation: x\n", "  explanation:\n"]
)
def test_KG_21_export_truth_scan_catches_explanation_as_a_key(payload: str) -> None:
    from sl_eval.api.export import leaks

    assert leaks(payload.encode())


@pytest.mark.parametrize(
    "payload", ["# Limits\nThe explanation of each metric is below.\n", '{"note": "an explanation"}']
)
def test_KG_21_export_truth_scan_allows_explanation_in_prose(payload: str) -> None:
    from sl_eval.api.export import leaks

    assert not leaks(payload.encode())
