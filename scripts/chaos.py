#!/usr/bin/env python3
"""OM-33 (§15 §18, REQ-012, T-SEC-06, KG-14 O2): compose-level fault targets for red-team family 6. SIMULATED faults.

    make chaos-cut LINK=ledger-postgres        chaos.py cut <link>         the link refuses connections
    make chaos-restore LINK=ledger-postgres    chaos.py restore <link>     re-enabled, every toxic removed
    make chaos-latency LINK=ledger-kafka MS=500  chaos.py latency <link> <ms>  one latency toxic (replaces an earlier one)
    (links: ledger-postgres, gateway-redis, ledger-kafka, gateway-ledger; gateway-ledger latency > 2 s in off = KG-14 6.1)
    make chaos-stop SVC=opa                    chaos.py stop <svc>         docker compose stop (allowlisted services only)
    make chaos-start SVC=opa                   chaos.py start <svc>        docker compose start

Links are the chaos profile's Toxiproxy proxies (infra/toxiproxy/toxiproxy.json), routed by infra/compose/chaos.yml.
Local stack only: the Toxiproxy API must be on loopback (TOXIPROXY_URL, default http://127.0.0.1:8474). Stdlib only.
Exit 0 = done, 1 = the stack refused or is not up, 2 = bad arguments or the stack is not routed through Toxiproxy
(nothing was sent). Review #188: before any link command, the consumer container's live env must name its toxiproxy
listener, so a cut on a plain `make up` stack can never be a silent no-op.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINKS = ("ledger-postgres", "gateway-redis", "ledger-kafka", "gateway-ledger")
SERVICES = ("ledger", "gateway", "opa", "redis", "postgres", "kafka", "sl-supervisor", "mcp-adapter")
PROFILES = ("core", "app", "events", "obs", "ui", "chaos")
LOOPBACK = ("127.0.0.1", "localhost", "::1")
LATENCY_TOXIC = "sl_latency"
MAX_MS = 60_000
# link -> (consuming service, env var it connects with, the toxiproxy listener that var must name when routed)
ROUTES = {
    "ledger-postgres": ("ledger", "SPRING_DATASOURCE_URL", "toxiproxy:15432"),
    "gateway-redis": ("gateway", "GATEWAY_REDIS_URI", "toxiproxy:16379"),
    "ledger-kafka": ("ledger", "LEDGER_KAFKA_BOOTSTRAP", "toxiproxy:19092"),
    "gateway-ledger": ("gateway", "GATEWAY_LEDGER_URL", "toxiproxy:18081"),
}
UP_HINT = 'start the stack with make up PROFILES="core app chaos" (add events for ledger-kafka)'


class Usage(Exception):
    """Bad arguments: exit 2, nothing sent."""


class Refused(Exception):
    """The stack is not up or refused: exit 1."""


def api_base() -> str:
    url = os.environ.get("TOXIPROXY_URL", "http://127.0.0.1:8474").rstrip("/")
    u = urllib.parse.urlsplit(url)
    if u.scheme != "http" or u.hostname not in LOOPBACK:
        raise Usage(f"TOXIPROXY_URL must be a loopback http URL (local stack only), got {url!r}")
    return url


def call(method: str, path: str, body: dict | None = None) -> object:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(api_base() + path, data=data, method=method, headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        if e.code == 404 and method == "DELETE":
            return None  # nothing to remove
        if e.code == 404:
            raise Refused(f"toxiproxy has no {path.split('/')[2]!r} link; restart the chaos profile so it reloads "
                          "infra/toxiproxy/toxiproxy.json") from None
        raise Refused(f"toxiproxy answered {e.code} for {method} {path}") from None
    except (urllib.error.URLError, OSError) as e:
        raise Refused(f"toxiproxy not reachable at {api_base()} ({getattr(e, 'reason', e)}); {UP_HINT}") from None


def link(name: str) -> str:
    if name not in LINKS:
        raise Usage(f"LINK must be one of {', '.join(LINKS)}; got {name!r}")
    return name


def service(name: str) -> str:
    if name not in SERVICES:
        raise Usage(f"SVC must be one of {', '.join(SERVICES)}; got {name!r}")
    return name


def millis(raw: str) -> int:
    if not (raw.isascii() and raw.isdigit()) or int(raw) > MAX_MS:
        raise Usage(f"MS must be whole milliseconds 0..{MAX_MS}; got {raw!r}")
    return int(raw)


def cut(name: str) -> str:
    call("POST", f"/proxies/{link(name)}", {"enabled": False})
    return f"{name} cut"


def restore(name: str) -> str:
    call("POST", f"/proxies/{link(name)}", {"enabled": True})
    toxics = call("GET", f"/proxies/{name}/toxics")
    for t in toxics if isinstance(toxics, list) else []:
        call("DELETE", f"/proxies/{name}/toxics/{urllib.parse.quote(t['name'], safe='')}")
    return f"{name} restored"


def latency(name: str, raw_ms: str) -> str:
    link(name)
    ms = millis(raw_ms)
    call("DELETE", f"/proxies/{name}/toxics/{LATENCY_TOXIC}")
    call("POST", f"/proxies/{name}/toxics", {"name": LATENCY_TOXIC, "type": "latency", "stream": "downstream",
                                             "toxicity": 1, "attributes": {"latency": ms, "jitter": 0}})
    return f"{name} +{ms} ms"


def compose_cmd() -> list[str]:
    return shlex.split(os.environ["_SL_TEST_COMPOSE"]) if os.environ.get("_SL_TEST_COMPOSE") else [
        "docker", "compose", "-f", str(ROOT / "infra/compose/docker-compose.yml"),
        "--env-file", os.environ.get("ENV_FILE", str(ROOT / ".env"))] + [a for p in PROFILES for a in ("--profile", p)]


def routed(name: str) -> None:
    """Refuse (exit 2) unless the consumer of `name` was created with the chaos.yml routing: its live env names the
    toxiproxy listener. A stopped or missing consumer is exit 1. Nothing is sent to toxiproxy before this passes."""
    svc, var, want = ROUTES[link(name)]
    try:
        r = subprocess.run(compose_cmd() + ["exec", "-T", svc, "printenv", var], capture_output=True, text=True,
                           timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(f"cannot read {svc}'s environment ({e}); {UP_HINT}") from None
    if r.returncode != 0 and r.stdout == "" and r.stderr.strip():
        raise Refused(f"cannot read {svc}'s environment: {r.stderr.strip()[:200]}; {UP_HINT}")
    if want not in r.stdout:
        raise Usage(f"REFUSED, not routed through toxiproxy: {svc} {var} does not name {want} "
                    f"({UP_HINT}, then recreate {svc})")


def compose(verb: str, name: str) -> str:
    service(name)
    cmd = compose_cmd()
    r = subprocess.run(cmd + [verb, name], capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused(f"docker compose {verb} {name} failed: {r.stderr.strip()[:300]}")
    return f"{name} {verb}ped" if verb == "stop" else f"{name} started"


COMMANDS = {"cut": (cut, 1), "restore": (restore, 1), "latency": (latency, 2), "stop": (lambda s: compose("stop", s), 1),
            "start": (lambda s: compose("start", s), 1)}


def main(argv: list[str]) -> int:
    try:
        if not argv or argv[0] not in COMMANDS or len(argv) != COMMANDS[argv[0]][1] + 1:
            raise Usage("usage: chaos.py cut|restore <link> · latency <link> <ms> · stop|start <service>")
        if argv[0] in ("cut", "restore", "latency"):
            link(argv[1])
            if argv[0] == "latency":
                millis(argv[2])
            api_base()
            routed(argv[1])
        print(f"chaos: {COMMANDS[argv[0]][0](*argv[1:])} (SIMULATED fault)")
        return 0
    except Usage as e:
        print(f"chaos: {e}", file=sys.stderr)
        return 2
    except Refused as e:
        print(f"chaos: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
