"""KG-21 §17 §21 · REQ-011 REQ-014 REQ-015 · T-DOC-01 · MET-12: the eval API serves openapi/eval.yaml 1.1.0."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from kg21_testlib import DEV, EVAL, ROOT, RUN, example, make_results
from referencing import Registry, Resource
from sl_eval.api.app import create_app
from sl_eval.api.store import StoreError

CONTRACTS = ROOT / "packages" / "contracts"


@pytest.fixture
def results(tmp_path: Path) -> Callable[..., Path]:
    return make_results(tmp_path)


SPEC = yaml.safe_load((CONTRACTS / "openapi" / "eval.yaml").read_text())
NOT_KG21 = {("post", "/v1/runs")}  # createRun belongs to the runner (KG-15)


def _registry() -> Registry:
    reg = Registry()
    for p in CONTRACTS.rglob("*.schema.json"):
        reg = reg.with_resource(p.resolve().as_uri(), Resource.from_contents(json.loads(p.read_text())))
    return reg


REGISTRY = _registry()


def _response_schema(path: str, method: str, code: str) -> dict[str, Any]:
    resp = SPEC["paths"][path][method]["responses"][code]
    if "$ref" in resp:  # components/responses/Error
        resp = SPEC["components"]["responses"][resp["$ref"].rsplit("/", 1)[1]]
    schema = resp["content"]["application/json"]["schema"]
    base = (CONTRACTS / "openapi").resolve().as_uri() + "/"
    if "$ref" in schema and schema["$ref"].startswith("#/components/schemas/"):
        schema = SPEC["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]]
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": base + "x.json", **schema}


def conforms(body: Any, path: str, method: str, code: str) -> None:
    errors = list(Draft202012Validator(_response_schema(path, method, code), registry=REGISTRY).iter_errors(body))
    assert not errors, [e.message for e in errors]


class Engine:
    """Stand-in for KG-20's replay engine: records requests, returns the contract example job."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(request)
        return dict(
            example("replay_job_paired"), replay_id="d0000000-0000-4000-8000-00000000000" + str(len(self.calls))
        )


@pytest.fixture
def client(results: Callable[..., Path]) -> TestClient:
    return TestClient(create_app(results(), contracts_dir=CONTRACTS, replay_engine=Engine()))


def test_KG_21_serves_every_eval_yaml_operation_but_createRun_REQ_015(client: TestClient) -> None:
    served = {(m, r.path) for r in client.app.routes for m in getattr(r, "methods", ())}  # type: ignore[attr-defined]
    served = {(m.lower(), p) for m, p in served}
    wanted = {(m, p) for p, ops in SPEC["paths"].items() for m in ops if m in ("get", "post")} - NOT_KG21
    assert wanted <= served, wanted - served


@pytest.mark.parametrize(
    ("url", "path"),
    [
        ("/v1/campaigns", "/v1/campaigns"),
        (f"/v1/campaigns/{DEV}", "/v1/campaigns/{campaign_id}"),
        (f"/v1/campaigns/{DEV}/runs", "/v1/campaigns/{campaign_id}/runs"),
        (f"/v1/campaigns/{DEV}/metrics", "/v1/campaigns/{campaign_id}/metrics"),
        (f"/v1/campaigns/{DEV}/export", "/v1/campaigns/{campaign_id}/export"),
        (f"/v1/runs/{RUN}", "/v1/runs/{run_id}"),
        (f"/v1/runs/{RUN}/grade", "/v1/runs/{run_id}/grade"),
        ("/v1/replays/d0000000-0000-4000-8000-000000000001", "/v1/replays/{replay_id}"),
    ],
)
def test_KG_21_every_200_conforms_to_eval_yaml(client: TestClient, url: str, path: str) -> None:
    r = client.get(url)
    assert r.status_code == 200, r.text
    conforms(r.json(), path, "get", "200")


def test_KG_21_campaigns_newest_first_and_filter_by_split(client: TestClient) -> None:
    assert [c["campaign_id"] for c in client.get("/v1/campaigns").json()["items"]] == [EVAL, DEV]
    assert [c["campaign_id"] for c in client.get("/v1/campaigns?split=dev").json()["items"]] == [DEV]


def test_KG_21_runs_filter_by_arm_and_page_with_cursor(results: Callable[..., Path]) -> None:
    root = results()
    lines = []
    for i in range(1, 76):
        run = dict(example("campaign_run"), run_id=f"3f2e1d0c-4b5a-4968-8776-{i:012d}", replicate=i)
        lines.append(json.dumps(run) + "\n")
    (root / DEV / "runs.jsonl").write_text("".join(lines))
    c = TestClient(create_app(root, contracts_dir=CONTRACTS))
    first = c.get(f"/v1/campaigns/{DEV}/runs").json()
    assert len(first["items"]) == 50 and first["next_cursor"]
    second = c.get(f"/v1/campaigns/{DEV}/runs", params={"cursor": first["next_cursor"]}).json()
    assert len(second["items"]) == 25 and second["next_cursor"] is None
    assert c.get(f"/v1/campaigns/{DEV}/runs", params={"arm_id": "rules"}).json()["items"] == []


@pytest.mark.parametrize(
    "url",
    [
        f"/v1/campaigns/{EVAL}/runs",
        f"/v1/campaigns/{EVAL}/metrics",
        f"/v1/campaigns/{EVAL}/export.zip",
        "/v1/runs/4f2e1d0c-4b5a-4968-8776-655443322111",
        "/v1/runs/4f2e1d0c-4b5a-4968-8776-655443322111/grade",
    ],
)
def test_KG_21_eval_campaign_results_hidden_until_ANALYZED_golden_rule_5(client: TestClient, url: str) -> None:
    r = client.get(url)
    assert r.status_code == 409 and r.json()["error_code"] == "STATE_CONFLICT", r.text
    conforms(r.json(), "/v1/campaigns/{campaign_id}/runs", "get", "409")


def test_KG_21_eval_export_NOT_READY_until_ANALYZED_golden_rule_5(client: TestClient) -> None:
    body = client.get(f"/v1/campaigns/{EVAL}/export").json()
    assert body["status"] == "NOT_READY" and "package_sha256" not in body


def test_KG_21_eval_campaign_served_once_ANALYZED(results: Callable[..., Path]) -> None:
    c = TestClient(create_app(results(eval_status="ANALYZED"), contracts_dir=CONTRACTS))
    assert c.get(f"/v1/campaigns/{EVAL}/runs").status_code == 200


def test_KG_21_replay_of_held_out_run_refused_before_ANALYZED_golden_rule_5(client: TestClient) -> None:
    req = dict(example("replay_request_action"), source_run_id="4f2e1d0c-4b5a-4968-8776-655443322111")
    r = client.post("/v1/replays", json=req, headers={"Idempotency-Key": "key-00001"})
    assert r.status_code == 409 and r.json()["error_code"] == "STATE_CONFLICT"


@pytest.mark.parametrize(
    "url",
    [
        "/v1/campaigns/c0000000-0000-4000-8000-00000000000f",
        "/v1/runs/00000000-0000-4000-8000-000000000000",
        "/v1/replays/00000000-0000-4000-8000-000000000000",
    ],
)
def test_KG_21_unknown_ids_fail_closed_403(client: TestClient, url: str) -> None:
    r = client.get(url)
    assert r.status_code == 403 and r.json()["error_code"] == "PERMISSION_DENIED"


def test_KG_21_dev_metrics_409_until_ANALYZED(results: Callable[..., Path]) -> None:
    root = results()
    camp = json.loads((root / DEV / "campaign.json").read_text())
    (root / DEV / "campaign.json").write_text(json.dumps(dict(camp, status="COMPLETE")))
    c = TestClient(create_app(root, contracts_dir=CONTRACTS))
    assert c.get(f"/v1/campaigns/{DEV}/metrics").status_code == 409
    assert c.get(f"/v1/campaigns/{DEV}/runs").status_code == 200  # dev runs are served while not ANALYZED


def test_KG_21_schema_invalid_result_file_refuses_to_start(results: Callable[..., Path]) -> None:
    root = results()
    run = dict(example("campaign_run"))
    del run["outcome"]  # GRADED without an outcome: the contract's if/then forbids it
    (root / DEV / "runs.jsonl").write_text(json.dumps(run) + "\n")
    with pytest.raises(StoreError, match=r"runs\.jsonl"):
        create_app(root, contracts_dir=CONTRACTS)


def test_KG_21_replay_post_delegates_to_engine_and_is_idempotent(results: Callable[..., Path]) -> None:
    engine = Engine()
    c = TestClient(create_app(results(), contracts_dir=CONTRACTS, replay_engine=engine))
    req = example("replay_request_action")
    first = c.post("/v1/replays", json=req, headers={"Idempotency-Key": "key-00001"})
    assert first.status_code == 202, first.text
    conforms(first.json(), "/v1/replays", "post", "202")
    again = c.post("/v1/replays", json=req, headers={"Idempotency-Key": "key-00001"})
    assert again.json() == first.json() and len(engine.calls) == 1
    other = c.post("/v1/replays", json=dict(req, targets=req["targets"][:1]), headers={"Idempotency-Key": "key-00001"})
    assert other.status_code == 409 and other.json()["error_code"] == "IDEMPOTENCY_CONFLICT"
    job = c.get(f"/v1/replays/{first.json()['replay_id']}")
    assert job.status_code == 200 and job.json() == first.json()


def test_KG_21_replay_post_rejects_invalid_request_422(client: TestClient) -> None:
    bad = dict(example("replay_request_action"), mode="BOTH")
    r = client.post("/v1/replays", json=bad, headers={"Idempotency-Key": "key-00002"})
    assert r.status_code == 422 and r.json()["error_code"] == "DOMAIN_INVALID"


def test_KG_21_replay_post_without_engine_is_typed_unavailable(results: Callable[..., Path]) -> None:
    c = TestClient(create_app(results(), contracts_dir=CONTRACTS))  # KG-20 not wired: PLANNED
    r = c.post("/v1/replays", json=example("replay_request_action"), headers={"Idempotency-Key": "key-00003"})
    assert r.status_code == 503 and r.json()["error_code"] == "RETRYABLE_UNAVAILABLE"


def test_KG_21_replay_stored_under_held_out_campaign_is_sealed_golden_rule_5(results: Callable[..., Path]) -> None:
    root = results()
    job = dict(
        example("replay_job_paired"),
        replay_id="d0000000-0000-4000-8000-0000000000ee",
        source_run_id="4f2e1d0c-4b5a-4968-8776-655443322111",
    )
    (root / EVAL / "replays").mkdir()
    (root / EVAL / "replays" / f"{job['replay_id']}.json").write_text(json.dumps(job))
    r = TestClient(create_app(root, contracts_dir=CONTRACTS)).get(f"/v1/replays/{job['replay_id']}")
    assert r.status_code == 409 and r.json()["error_code"] == "STATE_CONFLICT", r.text
