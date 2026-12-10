"""On-disk campaign layout, results JSONL, deviations log, resume scan, check and merge (KG-15 E8, E11-E13).

    <out>/<campaign_id>/campaign.json                 config hash + planned unit keys (written at freeze)
    <out>/<campaign_id>/shards/<i>of<n>/results.jsonl one line per terminal unit (fsync'd)
    <out>/<campaign_id>/shards/<i>of<n>/deviations.jsonl  every retry, abort and exclusion-relevant event
    <out>/<campaign_id>/shards/<i>of<n>/inflight/<unit_id>.json  marker while an attempt runs
    <out>/<campaign_id>/shards/<i>of<n>/units/<unit_id>/{manifest,record,grade,run_report}.json, trace.jsonl
    <out>/<campaign_id>/merged/results.jsonl (+ results.parquet when pyarrow is installed)

Everything under <out> is privileged raw output (experiments/runs/ is gitignored). Claude never reads it for an
eval or blind campaign; summaries go through `check` (counts only).
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sl_eval.runner import manifest as mf

JSON = dict[str, Any]
TERMINAL = ("GRADED", "FAILED_INFRA", "FAILED_ERROR", "NOT_GRADED")


def _append(path: Path, doc: JSON, lock: threading.Lock) -> None:
    line = json.dumps(doc, sort_keys=True, default=str) + "\n"
    with lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


def read_jsonl(path: Path) -> list[JSON]:
    if not path.exists():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue  # a torn last line from a kill: that unit is simply not done
    return out


@dataclass
class ShardDir:
    root: Path  # <out>/<campaign_id>/shards/<label>
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def results(self) -> Path:
        return self.root / "results.jsonl"

    @property
    def deviations(self) -> Path:
        return self.root / "deviations.jsonl"

    def unit_dir(self, unit_id: str) -> Path:
        return self.root / "units" / unit_id

    def inflight(self, unit_id: str) -> Path:
        return self.root / "inflight" / f"{unit_id}.json"

    def result(self, doc: JSON) -> None:
        _append(self.results, doc, self.lock)

    def deviation(self, doc: JSON) -> None:
        _append(self.deviations, doc, self.lock)

    def mark_inflight(self, unit_id: str, doc: JSON) -> None:
        mf.write(self.inflight(unit_id), doc)

    def clear_inflight(self, unit_id: str) -> None:
        self.inflight(unit_id).unlink(missing_ok=True)

    def stale_inflight(self) -> list[JSON]:
        d = self.root / "inflight"
        out = []
        for p in sorted(d.glob("*.json")) if d.exists() else []:
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except ValueError:
                out.append({"unit_id": p.stem, "attempt": 1})
        return out

    def done(self) -> dict[str, JSON]:
        """E12: a unit is done iff its results line exists, its manifest passes, and (if graded) grade.json exists."""
        out: dict[str, JSON] = {}
        for line in read_jsonl(self.results):
            uid = line.get("unit_id")
            if not uid or line.get("status") not in TERMINAL:
                continue
            udir = self.unit_dir(uid)
            m, _errs = mf.load_valid(udir / "manifest.json")
            if m is None:
                continue
            if line["status"] == "GRADED" and not (udir / "grade.json").is_file():
                continue
            out[uid] = line
        return out


def latest_lines(sd: ShardDir) -> list[JSON]:
    """One results line per unit key within a shard: the latest wins. A resumed unit whose earlier line had a bad
    manifest or missing grade is rerun and appends a second line (review #124); only that one counts. Two shards
    holding the same key is still a duplicate (merge refuses it)."""
    last: dict[str, JSON] = {}
    for line in read_jsonl(sd.results):
        last[line.get("key", "")] = line
    return list(last.values())


def shard_dirs(campaign_dir: Path) -> list[ShardDir]:
    base = campaign_dir / "shards"
    return [ShardDir(p) for p in sorted(base.iterdir()) if p.is_dir()] if base.exists() else []


def check(campaign_dir: Path) -> JSON:
    """`manifest-check` (NFR-06): every planned unit has a terminal results line and a schema-valid manifest.
    Prints counts only (safe during held-out campaigns)."""
    meta = json.loads((campaign_dir / "campaign.json").read_text(encoding="utf-8"))
    planned = set(meta["planned_units"])
    seen: dict[str, int] = {}
    invalid: list[str] = []
    status: dict[str, int] = {}
    excluded = 0
    for sd in shard_dirs(campaign_dir):
        for line in latest_lines(sd):
            key = line.get("key", "")
            seen[key] = seen.get(key, 0) + 1
            status[line.get("status", "?")] = status.get(line.get("status", "?"), 0) + 1
            m, _errs = mf.load_valid(sd.unit_dir(line.get("unit_id", "")) / "manifest.json")
            if m is None:
                invalid.append(key)
            elif m["exclusions"]:
                excluded += 1
    missing = sorted(planned - set(seen))
    extra = sorted(set(seen) - planned)
    dupes = sorted(k for k, n in seen.items() if n > 1)
    ok = not (missing or extra or dupes or invalid)
    return {
        "ok": ok,
        "planned": len(planned),
        "terminal": len(seen),
        "status": status,
        "excluded": excluded,
        "missing": len(missing),
        "extra": len(extra),
        "duplicates": len(dupes),
        "invalid_manifests": len(invalid),
        "missing_keys": missing[:20],
        "invalid_keys": sorted(invalid)[:20],
        "duplicate_keys": dupes[:20],
    }


def merge(campaign_dir: Path) -> JSON:
    """E13: the union of shards must equal the planned unit set exactly, with no duplicates, one config hash and
    every manifest valid. Otherwise nothing is written and the differences are listed."""
    meta = json.loads((campaign_dir / "campaign.json").read_text(encoding="utf-8"))
    report = check(campaign_dir)
    hashes = set()
    lines: list[JSON] = []
    for sd in shard_dirs(campaign_dir):
        sm = sd.root / "shard.json"
        if sm.exists():
            hashes.add(json.loads(sm.read_text(encoding="utf-8"))["config_hash"])
        lines.extend(latest_lines(sd))
    if hashes - {meta["config_hash"]}:
        report["ok"] = False
        report["config_hash_mismatch"] = sorted(hashes)
    if not report["ok"]:
        return report
    out = campaign_dir / "merged"
    out.mkdir(parents=True, exist_ok=True)
    lines.sort(key=lambda d: d["key"])
    (out / "results.jsonl").write_text("".join(json.dumps(d, sort_keys=True) + "\n" for d in lines), encoding="utf-8")
    try:
        import pyarrow as pa  # type: ignore[import-not-found]
        import pyarrow.parquet as pq  # type: ignore[import-not-found]

        flat = [
            {k: (json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else v) for k, v in d.items()}
            for d in lines
        ]
        pq.write_table(pa.Table.from_pylist(flat), out / "results.parquet")
        report["parquet"] = True
    except ImportError:
        report["parquet"] = False  # PLANNED: pyarrow arrives with KG-19's analysis stack
    report["merged_units"] = len(lines)
    return report
