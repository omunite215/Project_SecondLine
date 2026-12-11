"""KG-21: read-only store over campaign result directories, every file checked against packages/contracts.

Layout of one campaign (written by the runner, grader, stats and replay; KG-15 / KG-06 / KG-19 / KG-20):

    <root>/<campaign_id>/campaign.json            eval/campaign.schema.json
                         runs.jsonl               one eval/campaign_run.schema.json per line
                         grades/<run_id>.json     eval.yaml components/schemas/Grade
                         metrics_report.json      eval/metrics_report.schema.json (once ANALYZED)
                         replays/<replay_id>.json eval/replay_job.schema.json
                         package/**               extra files for the validation export (manifests, verifier
                                                  output, datasheet, model cards, limitations)
                         export/                  written by export.build_export; never read back as input

Fail closed: one schema-invalid file and the store refuses to load (StoreError), so nothing half-checked is served.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

JSON = dict[str, Any]
HELD_OUT = ("eval", "blind")


class StoreError(Exception):
    """A result file is missing, unreadable or doesn't match its contract schema."""


class Schemas:
    """Validators for contract schemas by path relative to packages/contracts (and eval.yaml component schemas)."""

    def __init__(self, contracts_dir: Path) -> None:
        self.dir = contracts_dir.resolve()
        reg: Registry = Registry()
        for p in self.dir.rglob("*.schema.json"):
            reg = reg.with_resource(p.as_uri(), Resource.from_contents(json.loads(p.read_text())))
        self.registry = reg
        self.openapi = yaml.safe_load((self.dir / "openapi" / "eval.yaml").read_text())

    @cache  # noqa: B019 (one Schemas per app; bounded by the contract's schema count)
    def validator(self, rel: str) -> Draft202012Validator:
        if rel.startswith("#/components/schemas/"):
            schema = dict(self.openapi["components"]["schemas"][rel.rsplit("/", 1)[1]])
            schema["$id"] = (self.dir / "openapi").as_uri() + "/component.json"
            return Draft202012Validator(schema, registry=self.registry)
        uri = (self.dir / rel).as_uri()
        return Draft202012Validator(self.registry.contents(uri), registry=self.registry)

    def check(self, rel: str, doc: Any, where: str) -> None:
        errors = sorted(self.validator(rel).iter_errors(doc), key=lambda e: list(e.path))
        if errors:
            raise StoreError(f"{where}: does not match {rel}: {errors[0].message[:200]}")


@dataclass
class Campaign:
    dir: Path
    doc: JSON
    runs: list[JSON]
    grades: dict[str, JSON] = field(default_factory=dict)
    metrics: JSON | None = None

    @property
    def id(self) -> str:
        return str(self.doc["campaign_id"])

    @property
    def held_out(self) -> bool:
        """Golden rule 5: an eval or blind campaign's results stay sealed until its frozen analysis ran."""
        return self.doc["split"] in HELD_OUT and self.doc["status"] != "ANALYZED"


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError) as e:
        raise StoreError(f"{p}: unreadable: {e}") from e


def load_campaign(d: Path, schemas: Schemas) -> tuple[Campaign, dict[str, JSON]]:
    """One campaign directory → (campaign, its stored replay jobs by id). Raises StoreError on any bad file."""
    doc = _read_json(d / "campaign.json")
    schemas.check("eval/campaign.schema.json", doc, f"{d.name}/campaign.json")
    if d.name != doc["campaign_id"]:
        raise StoreError(f"{d}: directory name is not the campaign_id")
    runs: list[JSON] = []
    runs_file = d / "runs.jsonl"
    lines = runs_file.read_text().splitlines() if runs_file.exists() else []
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            run = json.loads(line)
        except ValueError as e:
            raise StoreError(f"{d.name}/runs.jsonl:{n}: unreadable: {e}") from e
        schemas.check("eval/campaign_run.schema.json", run, f"{d.name}/runs.jsonl:{n}")
        if run["campaign_id"] != doc["campaign_id"]:
            raise StoreError(f"{d.name}/runs.jsonl:{n}: run of another campaign")
        runs.append(run)
    c = Campaign(d, doc, runs)
    for g in sorted((d / "grades").glob("*.json")):
        grade = _read_json(g)
        schemas.check("#/components/schemas/Grade", grade, f"{d.name}/grades/{g.name}")
        c.grades[grade["run_id"]] = grade
    if (d / "metrics_report.json").exists():
        c.metrics = _read_json(d / "metrics_report.json")
        schemas.check("eval/metrics_report.schema.json", c.metrics, f"{d.name}/metrics_report.json")
        for m in c.metrics["metrics"]:  # Q6: the reasons account for every excluded unit (not expressible in schema)
            if sum(m.get("exclusions", {}).values()) != m["n_excluded"]:
                raise StoreError(f"{d.name}/metrics_report.json: {m['metric_id']} exclusions don't sum to n_excluded")
    replays: dict[str, JSON] = {}
    for r in sorted((d / "replays").glob("*.json")):
        job = _read_json(r)
        schemas.check("eval/replay_job.schema.json", job, f"{d.name}/replays/{r.name}")
        replays[job["replay_id"]] = job
    return c, replays


class ResultsStore:
    def __init__(self, root: Path, schemas: Schemas) -> None:
        self.schemas = schemas
        self.campaigns: dict[str, Campaign] = {}
        self.replays: dict[str, tuple[Campaign, JSON]] = {}  # replay_id → (owning campaign, job): sealed with it
        self._run_index: dict[str, tuple[Campaign, JSON]] = {}
        for d in sorted(p for p in root.iterdir() if (p / "campaign.json").exists()) if root.exists() else []:
            c, replays = load_campaign(d, schemas)
            self.campaigns[c.id] = c
            self.replays.update({rid: (c, job) for rid, job in replays.items()})
            for run in c.runs:
                if run["run_id"] in self._run_index:
                    raise StoreError(f"run {run['run_id']} appears twice")
                self._run_index[run["run_id"]] = (c, run)

    def run(self, run_id: str) -> tuple[Campaign, JSON] | None:
        return self._run_index.get(run_id)
