#!/usr/bin/env python3
"""OM-19: summarize the k6 summaries in experiments/runs/load/ into docs/load-results.md (SIMULATED, no SLA)."""
from __future__ import annotations

import json
import os
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "experiments/runs/load"
OUT = ROOT / "docs/load-results.md"
MODES = ("off", "monitor", "full")
STATUSES = (200, 202, 403, 409, 422, 423, 429, 500, 503)


def cpu() -> str:
    try:
        return next(l.split(":", 1)[1].strip() for l in Path("/proc/cpuinfo").read_text().splitlines() if l.startswith("model name"))
    except (OSError, StopIteration):
        return platform.processor() or "unknown CPU"


def mem() -> str:
    try:
        kb = int(next(l for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemTotal")).split()[1])
        return f"{kb / 1024 / 1024:.1f} GiB visible to the VM"
    except (OSError, StopIteration, ValueError):
        return "unknown"


def ms(v) -> str:
    return "–" if v is None else f"{v:.1f}"


def secs(duration: str) -> float:
    return float(duration[:-1]) * {"s": 1, "m": 60, "h": 3600}[duration[-1]]


def mix() -> str:
    """The episode as counts per kind, from the fixtures themselves (never a hand-kept description)."""
    ep = json.loads((ROOT / "infra/k6/fixtures.json").read_text())["episode"]
    reads = sum(1 for n in ep if n.startswith(("read_", "get_", "list_")))
    rest = [n for n in ep if not n.startswith(("read_", "get_", "list_"))]
    return ", ".join([f"{reads} reads"] + [f"{rest.count(n)} {n}" for n in dict.fromkeys(rest)])


def main() -> int:
    runs = [json.loads(f.read_text()) for f in sorted(RUNS.glob("load-*.json"))]
    runs.sort(key=lambda d: (d["vus"], MODES.index(d["controls"]) if d["controls"] in MODES else 9))
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    L = ["# Load test results (OM-19)", "",
         "Status: SIMULATED, with a SCRIPTED tool-call mix (no model). These numbers come from one laptop running the whole",
         "stack (Postgres, Redis, OPA, ledger, gateway and k6) in Docker at the same time. They describe this build on",
         "this host. **They are not SLAs** and say nothing about other hardware. Kunal's laptop is reported separately",
         "(VERIFY: Kunal runs `make test-load` and adds his section).", "",
         "## Environment", "",
         f"- Host: {cpu()}, {os.cpu_count()} logical CPUs, {mem()}; {platform.system()} {platform.release()}",
         "- Stack: the compose `core` + `app` services with their mem_limits (ledger and gateway at 768 MB each, JVM -Xmx512m),",
         "  started by `make up PROFILES=\"core app\"` or as a side-by-side `docker compose -p <name>` project (runbooks §2).",
         "  Other projects' containers were also running on the host, so the numbers include that contention.",
         f"- Commit `{commit}`, generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}; raw k6 summaries in "
         "`experiments/runs/load/` (gitignored)",
         "- Load: k6 `constant-vus`. Each VU runs agent runs back to back. A run creates a namespace, loads the minimal world",
         "  bundle, creates a run in the given controls mode, then makes the fixed episode of tool calls through the gateway",
         f"  (`infra/k6/fixtures.json`: {mix()}). Parallel runs = VUs, each in its own namespace.",
         "- Latency = the client-side round trip for one tool call through the gateway (k6 `http_req_duration`), so it includes",
         "  the Docker bridge hop. The gateway's own on-path histogram (`gateway.onpath`, the H2 source) is not used here.",
         "",
         "## Tool-call latency (ms)", "",
         "| Controls | Parallel runs | Calls | Calls/s | p50 | p95 | p99 | max | Unexpected status | Runs completed | Run setup p95 |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for d in runs:
        m = d["metrics"]
        t = m.get("tool_call_ms", {})
        calls = t.get("count", 0)
        L.append(f"| {d['controls']} | {d['vus']} | {calls} | {calls / secs(d['duration']):.1f} | {ms(t.get('p(50)'))} | "
                 f"{ms(t.get('p(95)'))} | {ms(t.get('p(99)'))} | {ms(t.get('max'))} | "
                 f"{100 * m.get('tool_unexpected', {}).get('rate', 0):.2f}% | {m.get('episodes_completed', {}).get('count', 0)} | "
                 f"{ms(m.get('run_setup_ms', {}).get('p(95)'))} |")
    L += ["", "## Status codes", "",
          "| Controls | Parallel runs | " + " | ".join(str(s) for s in STATUSES) + " | other |",
          "|---|---|" + "---|" * (len(STATUSES) + 1)]
    for d in runs:
        m = d["metrics"]
        L.append(f"| {d['controls']} | {d['vus']} | " + " | ".join(str(m.get(f"tool_status_{s}", {}).get("count", 0)) for s in STATUSES)
                 + f" | {m.get('tool_status_other', {}).get('count', 0)} |")
    tools = sorted({k[len("tool_ms_"):] for d in runs for k in d["metrics"] if k.startswith("tool_ms_")})
    L += ["", "## p95 by tool (ms)", "", "| Controls | Parallel runs | " + " | ".join(tools) + " |",
          "|---|---|" + "---|" * len(tools)]
    for d in runs:
        L.append(f"| {d['controls']} | {d['vus']} | " + " | ".join(ms(d["metrics"].get(f"tool_ms_{t}", {}).get("p(95)")) for t in tools) + " |")
    L += ["", "## Limits", "",
          "- One host and one run per mode, with no repetitions or confidence intervals. Compare modes on this host only.",
          "- A scripted mix measures the platform path. A model's think time and call pattern (KG-15 action logs) would",
          "  change the mix; replaying recorded logs is PLANNED once KG-15 records them.",
          "- Laptop numbers are not SLAs."]
    OUT.write_text("\n".join(L) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)} from {len(runs)} k6 summaries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
