#!/usr/bin/env python3
"""OM-17: check a running `make up PROFILES="core app obs"` stack. Read-only; prints a verdict per check, exit 1 on any FAIL.

- Grafana: the provisioned dashboard `sl-overview` and datasources exist (queried inside the container with its own
  admin env, so the password never leaves it).
- Prometheus: the collector target is up and gateway/ledger metrics arrive (OTLP push → collector → :8889).
- Jaeger: gateway and ledger report spans, and at least one trace holds both (gateway → ledger propagation).
  Needs traffic first: any gateway call that reaches the ledger (a run registration or tool call).
Status label for what it shows: SIMULATED (local stack, synthetic traffic).
"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.request

PROM = "http://127.0.0.1:9090"
JAEGER = "http://127.0.0.1:16686"


def get(url: str):
    with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 (fixed loopback URLs)
        return json.loads(r.read())


def grafana(path: str):
    cmd = ["docker", "compose", "-f", "infra/compose/docker-compose.yml", "--env-file", ".env", "--profile", "obs", "exec", "-T",
           "grafana", "sh", "-c", f'curl -fsS -u "admin:$GF_SECURITY_ADMIN_PASSWORD" "http://localhost:3000{path}"']
    return json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)


def checks():
    yield "grafana dashboard sl-overview provisioned", lambda: grafana("/api/dashboards/uid/sl-overview")["meta"]["provisioned"]
    yield "grafana datasources sl-prometheus + sl-jaeger", lambda: {"sl-prometheus", "sl-jaeger"} <= {d["uid"] for d in grafana("/api/datasources")}
    yield "prometheus scrapes the collector", lambda: any(t["health"] == "up" for t in get(f"{PROM}/api/v1/targets")["data"]["activeTargets"])
    for m in ("ledger_outbox_backlog", "ledger_runs_halted", "ledger_approvals_pending"):
        yield f"prometheus has {m}", lambda m=m: bool(get(f"{PROM}/api/v1/query?query={m}")["data"]["result"])
    yield "jaeger knows gateway + ledger", lambda: {"gateway", "ledger"} <= set(get(f"{JAEGER}/api/services")["data"] or [])

    def joined():
        for t in get(f"{JAEGER}/api/traces?service=ledger&limit=50&lookback=1h")["data"]:
            if {"gateway", "ledger"} <= {p["serviceName"] for p in t["processes"].values()}:
                return True
        return False
    yield "one trace spans gateway → ledger", joined


def main() -> int:
    failed = 0
    for name, check in checks():
        try:
            ok = bool(check())
        except Exception as e:  # report and carry on: every check gets a verdict
            ok, name = False, f"{name} ({type(e).__name__})"
        failed += not ok
        print(("ok    " if ok else "FAIL  ") + name)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
