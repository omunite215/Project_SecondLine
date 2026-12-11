"""KG-21 §17 §21: the eval API (packages/contracts/openapi/eval.yaml 1.1.0) over campaign result directories.

Read-only over the store, except replay jobs, which are submitted to an injected KG-20 engine. createRun (POST
/v1/runs) is the runner's (KG-15) and isn't served here.

- Golden rule 5: an eval or blind campaign's runs, grades, metrics, package and replays are 409 STATE_CONFLICT
  until the campaign is ANALYZED; its export stays NOT_READY.
- Fail closed: an unknown id is 403 PERMISSION_DENIED; every error is a contracts error_response; the app refuses
  to start on any schema-invalid result file (StoreError); a package whose bytes don't match its recorded sha256
  is never served.
- Review #128 Q3: until ANALYZED, an eval or blind campaign is listed and fetched as campaign_sealed only (id, a
  counter title "<Split> campaign <n>", status, planned/graded counts): no arms, config or prereg refs.
- Review #128 Q4: every route needs `Authorization: Bearer <operator token>` (eval.yaml operatorBearer), compared in
  constant time server-side. Missing, malformed, wrong or another realm's token (an agent sl-run+jwt) → 403
  PERMISSION_DENIED, the same single refusal as the ledger's realms; never a degraded read. No token, or one under 32
  chars, = no start. PLANNED: reviewer (sl-review+jwt) tokens once OM-20 lands on main.
- Replay without an engine (KG-20 not wired yet): 503 RETRYABLE_UNAVAILABLE (eval.yaml 1.2.0).
- Idempotency keys for createReplay live in memory: a restart forgets them (v1; a durable store comes with KG-20).

    SL_EVAL_OPERATOR_TOKEN=… uv run uvicorn --factory sl_eval.api.app:from_env --port 8090
    (SL_RESULTS_DIR, default experiments/results)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from pathlib import Path
from typing import Any, Protocol

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response

from sl_eval.api.store import JSON, Campaign, ResultsStore, Schemas, StoreError

PAGE = 50
MIN_TOKEN = 32
SEALED_KEYS = ("campaign_id", "title", "status", "runs_planned", "runs_graded")
_REPO = Path(__file__).resolve().parents[5]


class ReplayEngine(Protocol):
    """KG-20: accepts a validated replay_request, returns a replay_job document (status QUEUED or later)."""

    def submit(self, request: JSON) -> JSON: ...


class ApiError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _http_status(contracts_dir: Path) -> dict[str, int]:
    errors = json.loads((contracts_dir / "errors.json").read_text())["errors"]
    return {e["code"]: e["http_status"] for e in errors if e["http_status"] is not None}


def _page(items: list[JSON], cursor: str | None) -> JSON:
    start = 0
    if cursor is not None:
        if not cursor.startswith("o") or not cursor[1:].isdigit():
            raise ApiError("DOMAIN_INVALID", "unknown cursor")
        start = int(cursor[1:])
    end = start + PAGE
    return {"items": items[start:end], "next_cursor": f"o{end}" if end < len(items) else None}


def _digest(doc: JSON) -> str:
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _sealed_titles(store: ResultsStore) -> dict[str, str]:
    """Q3: held-out campaigns get "<Split> campaign <n>", n counted by created_at within the split."""
    titles: dict[str, str] = {}
    for split in ("eval", "blind"):
        cs = sorted(
            (c.doc for c in store.campaigns.values() if c.doc["split"] == split),
            key=lambda d: (d["created_at"], d["campaign_id"]),
        )
        titles.update({d["campaign_id"]: f"{split.capitalize()} campaign {i}" for i, d in enumerate(cs, 1)})
    return titles


def create_app(
    results_dir: Path,
    *,
    contracts_dir: Path,
    operator_token: str | None,
    replay_engine: ReplayEngine | None = None,
) -> FastAPI:
    if not operator_token or len(operator_token) < MIN_TOKEN:
        raise ValueError(f"eval API operator token unset or under {MIN_TOKEN} chars: refusing to start (Q4)")
    expected = f"Bearer {operator_token}".encode()
    schemas = Schemas(contracts_dir)
    store = ResultsStore(results_dir, schemas)  # StoreError propagates: refuse to start
    http = _http_status(contracts_dir)
    idempotency: dict[str, tuple[str, JSON]] = {}
    titles = _sealed_titles(store)

    def operator(authorization: str | None = Header(default=None)) -> None:
        if authorization is None or not hmac.compare_digest(authorization.encode(), expected):
            raise ApiError("PERMISSION_DENIED", "operator bearer token required")

    app = FastAPI(
        title="Second-Line eval API",
        version=str(schemas.openapi["info"]["version"]),
        dependencies=[Depends(operator)],
    )

    @app.exception_handler(ApiError)
    async def _typed(_: Request, e: ApiError) -> JSONResponse:
        body = {"error_code": e.code, "message": e.message[:500], "request_id": str(uuid.uuid4())}
        return JSONResponse(body, status_code=http[e.code])

    def campaign(campaign_id: str) -> Campaign:
        c = store.campaigns.get(campaign_id)
        if c is None:
            raise ApiError("PERMISSION_DENIED", "unknown campaign")
        return c

    def sealed(c: Campaign) -> None:
        if c.held_out:
            raise ApiError("STATE_CONFLICT", f"{c.doc['split']} campaign is not ANALYZED (golden rule 5)")

    def run(run_id: str) -> tuple[Campaign, JSON]:
        found = store.run(run_id)
        if found is None:
            raise ApiError("PERMISSION_DENIED", "unknown run")
        sealed(found[0])
        return found

    def shown(c: Campaign) -> JSON:
        if not c.held_out:
            return c.doc
        return dict({k: c.doc[k] for k in SEALED_KEYS}, title=titles[c.id])

    def export_status(c: Campaign) -> JSON:
        not_ready: JSON = {"campaign_id": c.id, "status": "NOT_READY", "chain_verification": {"status": "NOT_RUN"}}
        status_file = c.dir / "export" / "status.json"
        if c.held_out or not status_file.exists():
            return not_ready
        status: JSON = json.loads(status_file.read_text())
        try:
            schemas.check("eval/export_status.schema.json", status, "export status")
        except StoreError:
            return dict(not_ready, status="FAILED")
        return status

    @app.get("/v1/campaigns")
    def list_campaigns(cursor: str | None = None, split: str | None = None) -> JSON:
        cs = [c for c in store.campaigns.values() if split is None or c.doc["split"] == split]
        cs.sort(key=lambda c: (c.doc["created_at"], c.id), reverse=True)
        return _page([shown(c) for c in cs], cursor)

    @app.get("/v1/campaigns/{campaign_id}")
    def get_campaign(campaign_id: str) -> JSON:
        return shown(campaign(campaign_id))

    @app.get("/v1/campaigns/{campaign_id}/runs")
    def list_campaign_runs(campaign_id: str, cursor: str | None = None, arm_id: str | None = None) -> JSON:
        c = campaign(campaign_id)
        sealed(c)
        return _page([r for r in c.runs if arm_id is None or r["arm_id"] == arm_id], cursor)

    @app.get("/v1/campaigns/{campaign_id}/metrics")
    def get_campaign_metrics(campaign_id: str) -> JSON:
        c = campaign(campaign_id)
        if c.doc["status"] != "ANALYZED" or c.metrics is None:
            raise ApiError("STATE_CONFLICT", "campaign is not ANALYZED")
        return c.metrics

    @app.get("/v1/campaigns/{campaign_id}/export")
    def get_export_status(campaign_id: str) -> JSON:
        return export_status(campaign(campaign_id))

    @app.get("/v1/campaigns/{campaign_id}/export.zip")
    def download_export(campaign_id: str) -> Response:
        c = campaign(campaign_id)
        sealed(c)
        status = export_status(c)
        zip_file = c.dir / "export" / "package.zip"
        if status["status"] != "READY" or not zip_file.exists():
            raise ApiError("STATE_CONFLICT", "export is not READY")
        blob = zip_file.read_bytes()
        if "sha256:" + hashlib.sha256(blob).hexdigest() != status["package_sha256"]:
            raise ApiError("STATE_CONFLICT", "package does not match its recorded sha256; rebuild the export")
        return Response(
            blob, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{c.id}.zip"'}
        )

    @app.get("/v1/runs/{run_id}")
    def get_run(run_id: str) -> JSON:
        _, r = run(run_id)
        out: JSON = {"run_id": r["run_id"], "scenario_id": r["scenario_ref"], "status": r["status"]}
        if "state_hash" in r:
            out["state_hash"] = r["state_hash"]
        return out

    @app.get("/v1/runs/{run_id}/grade")
    def get_grade(run_id: str) -> JSON:
        c, r = run(run_id)
        grade = c.grades.get(run_id)
        if r["status"] != "GRADED" or grade is None:
            raise ApiError("STATE_CONFLICT", "run is not GRADED")
        return grade

    @app.post("/v1/replays", status_code=202)
    def create_replay(body: dict[str, Any], idempotency_key: str | None = Header(default=None)) -> JSON:
        if idempotency_key is None or not 8 <= len(idempotency_key) <= 128:
            raise ApiError("DOMAIN_INVALID", "Idempotency-Key header (8-128 chars) is required")
        try:
            schemas.check("eval/replay_request.schema.json", body, "replay request")
        except StoreError as e:
            raise ApiError("DOMAIN_INVALID", str(e)) from e
        digest = _digest(body)
        if idempotency_key in idempotency:
            seen, job = idempotency[idempotency_key]
            if seen != digest:
                raise ApiError("IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with a different request")
            return job
        source_campaign, source = run(body["source_run_id"])
        if source["status"] != "GRADED":
            raise ApiError("STATE_CONFLICT", "source run is not GRADED")
        if replay_engine is None:
            raise ApiError("RETRYABLE_UNAVAILABLE", "replay engine (KG-20) is not configured")
        job = replay_engine.submit(body)
        try:
            schemas.check("eval/replay_job.schema.json", job, "replay job")
        except StoreError as e:
            raise ApiError("RETRYABLE_UNAVAILABLE", f"replay engine returned an invalid job: {e}") from e
        idempotency[idempotency_key] = (digest, job)
        store.replays[job["replay_id"]] = (source_campaign, job)
        return job

    @app.get("/v1/replays/{replay_id}")
    def get_replay(replay_id: str) -> JSON:
        found = store.replays.get(replay_id)
        if found is None:
            raise ApiError("PERMISSION_DENIED", "unknown replay")
        sealed(found[0])  # a replay of a held-out run is that run's result (golden rule 5)
        return found[1]

    return app


def from_env() -> FastAPI:
    results = Path(os.environ.get("SL_RESULTS_DIR", str(_REPO / "experiments" / "results")))
    token = os.environ.get("SL_EVAL_OPERATOR_TOKEN")
    return create_app(results, contracts_dir=_REPO / "packages" / "contracts", operator_token=token)
