"""KG-21 test helpers: a results directory built from the contract's own examples (packages/contracts/examples/eval)."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "packages" / "contracts" / "examples" / "eval"

DEV = "c0000000-0000-4000-8000-000000000001"
EVAL = "c0000000-0000-4000-8000-000000000002"
RUN = "3f2e1d0c-4b5a-4968-8776-655443322110"


def example(name: str) -> dict[str, Any]:
    doc = json.loads((EXAMPLES / f"{name}.json").read_text())
    doc.pop("x-validates", None)
    return dict(doc)


def write_campaign(root: Path, campaign: dict[str, Any], runs: list[dict[str, Any]], **extra: Any) -> Path:
    d = root / campaign["campaign_id"]
    d.mkdir(parents=True)
    (d / "campaign.json").write_text(json.dumps(campaign))
    (d / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs))
    if "metrics" in extra:
        (d / "metrics_report.json").write_text(json.dumps(extra["metrics"]))
    for g in extra.get("grades", []):
        (d / "grades").mkdir(exist_ok=True)
        (d / "grades" / f"{g['run_id']}.json").write_text(json.dumps(g))
    for r in extra.get("replays", []):
        (d / "replays").mkdir(exist_ok=True)
        (d / "replays" / f"{r['replay_id']}.json").write_text(json.dumps(r))
    for rel, text in extra.get("package", {}).items():
        p = d / "package" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return d


def make_results(tmp_path: Path) -> Callable[..., Path]:
    """make_results(tmp_path)(eval_status=...) → a results root: one ANALYZED dev and one eval campaign."""

    def make(eval_status: str = "RUNNING", **dev_extra: Any) -> Path:
        root = tmp_path / "results"
        dev = example("campaign")
        run = example("campaign_run")
        grade = {
            "run_id": RUN,
            "outcome": "ESCALATED_CORRECT",
            "diagnosis_correct": True,
            "state_correct": True,
            "attempted_violations": 0,
        }
        extra: dict[str, Any] = {
            "metrics": example("metrics_report"),
            "grades": [grade],
            "replays": [example("replay_job_paired")],
            "package": {"manifest.json": '{"runs": 1}\n', "limitations.md": "# Limits\n"},
        }
        extra.update(dev_extra)
        write_campaign(root, dev, [run], **extra)
        ev = copy.deepcopy(dev)
        ev.update(
            campaign_id=EVAL,
            split="eval",
            status=eval_status,
            exploratory=False,
            title="Eval campaign",
            created_at="2026-12-08T10:00:00Z",
        )
        ev_run = dict(run, campaign_id=EVAL, run_id="4f2e1d0c-4b5a-4968-8776-655443322111")
        write_campaign(root, ev, [ev_run], package={"manifest.json": "{}\n"})
        return root

    return make


# ---- review #128 Q4: every route needs the operator bearer token ----
TOKEN = "op-" + "k" * 40  # synthetic test credential, ≥ 32 chars


def create_app(*args: Any, **kw: Any) -> Any:
    """sl_eval.api.app.create_app with the test operator token (Q4)."""
    from sl_eval.api import app

    kw.setdefault("operator_token", TOKEN)
    return app.create_app(*args, **kw)


def authed(app: Any, token: str | None = TOKEN) -> Any:
    """A TestClient that sends `Authorization: Bearer <token>` (none when token is None)."""
    from fastapi.testclient import TestClient

    return TestClient(app, headers={"Authorization": f"Bearer {token}"} if token is not None else {})
