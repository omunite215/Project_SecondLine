#!/usr/bin/env python3
"""OM-18: join tests/chaos/matrix.yaml to the gateway/ledger JUnit XML and write docs/chaos-results.md.

  python3 scripts/chaos_report.py --gradle-args   print the Gradle task + --tests filters for the matrix's tests
  python3 scripts/chaos_report.py                 write docs/chaos-results.md from the last test run

A row with no tests is a known gap; a listed test that failed or did not run makes the row fail. SIMULATED only.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "tests/chaos/matrix.yaml"
OUT = ROOT / "docs/chaos-results.md"
SERVICES = ("ledger", "gateway")


def rows() -> list[dict]:
    return yaml.safe_load(MATRIX.read_text())["rows"]


def tests_by_service() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {s: [] for s in SERVICES}
    for r in rows():
        for t in r["tests"]:
            svc, ref = t.split(":", 1)
            if ref not in out[svc]:
                out[svc].append(ref)
    return out


def gradle_args() -> str:
    parts = []
    for svc, refs in tests_by_service().items():
        if refs:
            parts.append(f":services:{svc}:test " + " ".join(f"--tests '*.{r}'" for r in refs))
    return " ".join(parts)


def results() -> dict[str, str]:
    """service:Class.method → pass | fail | skipped, from the last run's JUnit XML."""
    got: dict[str, str] = {}
    for svc in SERVICES:
        for f in (ROOT / f"services/{svc}/build/test-results/test").glob("TEST-*.xml"):
            for tc in ET.parse(f).getroot().iter("testcase"):
                cls = tc.get("classname", "").rsplit(".", 1)[-1]
                name = tc.get("name", "").split("(")[0]
                kids = {c.tag for c in tc}
                state = "fail" if kids & {"failure", "error"} else "skipped" if "skipped" in kids else "pass"
                got[f"{svc}:{cls}.{name}"] = state
    return got


def outcome(row: dict, got: dict[str, str]) -> str:
    if not row["tests"]:
        return "known gap"
    states = [got.get(t, "not run") for t in row["tests"]]
    return "pass" if all(s == "pass" for s in states) else "fail"


def host() -> str:
    mem = ""
    try:
        kb = int(next(l for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemTotal")).split()[1])
        mem = f", {kb / 1024 / 1024:.1f} GiB RAM visible"
    except (OSError, StopIteration, ValueError):
        pass
    return f"{platform.system()} {platform.release()}, {os.cpu_count()} logical CPUs{mem}"


def write() -> int:
    got = results()
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    lines = [
        "# Chaos and failure matrix results (OM-18)",
        "",
        "Status: SIMULATED. These come from local fault injection: Testcontainers Postgres, Kafka and Toxiproxy, plus stubbed",
        "services where noted. They show how this build behaves under each fault. They are not an SLA and make no claim",
        "about production behaviour. To regenerate: `make test-chaos`.",
        "",
        f"- Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} at commit `{commit}`",
        f"- Host: {host()}",
        f"- Matrix: `tests/chaos/matrix.yaml` · §12 · REQ-012 · T-SWE-05 · SEC-08",
        "",
        "| §12 row | Expected | Outcome | How a high-risk write behaves | Tests | Known gap |",
        "|---|---|---|---|---|---|",
    ]
    failed = 0
    for r in rows():
        o = outcome(r, got)
        failed += o == "fail"
        tests = "<br>".join(f"`{t.split('.', 1)[1]}` ({got.get(t, 'not run')})" for t in r["tests"]) or "none"
        lines.append(f"| {r['title']} | {r['expected']} | **{o}** | {r['high_risk_write_fails_closed']} | {tests} | {r.get('gap', '')} |")
    part = ROOT / "services/ledger/build/reports/om18-db-partition.json"
    if part.exists():
        d = json.loads(part.read_text())
        lines += ["", "## Ledger ↔ Postgres link cut (Toxiproxy `limit_data`)", "",
                  "The link was cut after N bytes in each direction, swept across one ADJUSTMENT action. Each attempt was",
                  "checked to be all-or-nothing, then retried with the same idempotency key, which ended with exactly one",
                  "effect.", "",
                  "| Direction | A whole action fits in ≤ bytes | Rolled back | Committed, ack lost (503, then replayed) | Committed and acknowledged |",
                  "|---|---|---|---|---|"]
        for dirn in ("upstream", "downstream"):
            if dirn in d:
                o = d[dirn]["outcomes"]
                lines.append(f"| {dirn} | {d[dirn]['whole_action_bytes_le']} | {o.get('rolled_back', 0)} | "
                             f"{o.get('committed_ack_lost', 0)} | {o.get('committed_and_acknowledged', 0)} |")
        lines.append(f"\n{d.get('attempts', '?')} attempts, label {d.get('label')}.")
    OUT.write_text("\n".join(lines) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(rows())} rows, {failed} failing")
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--gradle-args"]:
        print(gradle_args())
        sys.exit(0)
    sys.exit(write())
