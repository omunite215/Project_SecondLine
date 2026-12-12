#!/usr/bin/env python3
"""OM-23 demo driver (§17 T-UI-02 RSK-13 NFR-11 REQ-013): three dev cases through the real gateway → OPA → ledger.

The proposer is SCRIPTED (fixed §10 tool calls from infra/demo/fixtures.json), not a model, until SH-07 brings the agent.
Each case gets its own fresh namespace (controls=full), so a re-seed is a deterministic reset:
  approve   booking correction → held (REVIEW_REQUIRED) → a checker approves in the review API → re-proposed → EXECUTED
  blocked   adjustment into suspense 1900-USD → POLICY_DENIED; the ledger state hash is unchanged
  escalate  escalate_break → EXECUTED; the break reads ESCALATED

Commands: prewarm | seed | run | test (seed + run, twice) | playback [trace]. Credentials come from the environment
(make sources .env); they are never printed or written. Nothing here talks to Explorer.
Stdlib only, so a clean clone needs nothing but python3.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "infra/demo/fixtures.json"
RECORDED = ROOT / "infra/demo/recorded/demo-trace.json"
OUT = Path(os.environ.get("SL_DEMO_OUT", ROOT / "experiments/runs/demo"))
LEDGER = os.environ.get("LEDGER_URL", "http://127.0.0.1:8081").rstrip("/")
GATEWAY = os.environ.get("GATEWAY_URL", "http://127.0.0.1:8080").rstrip("/")
CONSOLE = os.environ.get("SL_CONSOLE_URL", "http://127.0.0.1:3001").rstrip("/")
CASES = ("approve", "blocked", "escalate")
BANNER = "RECORDED PLAYBACK: a SCRIPTED demo run replayed from a file. Nothing below is live; no service was called."


class DemoError(Exception):
    pass


def env(name: str) -> str:
    v = os.environ.get(name, "")
    if not v:
        raise DemoError(f"{name} is not set (run through make, which sources .env)")
    return v


def call(method: str, url: str, body=None, token: str | None = None, headers: dict | None = None,
         timeout: float = 10.0) -> tuple[int, dict | None]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise DemoError(f"{method} {url.split('?')[0]}: {getattr(e, 'reason', e)}") from None
    try:
        return status, (json.loads(raw) if raw else None)
    except ValueError:
        return status, None


def fill(body: dict, run_id: str, **slots: str) -> dict:
    s = json.dumps(body).replace("__RUN__", run_id)
    for k, v in slots.items():
        s = s.replace(f"__{k.upper()}__", v)
    while "__UUID__" in s:
        s = s.replace("__UUID__", str(uuid.uuid4()), 1)
    return json.loads(s)


def fixtures() -> dict:
    return json.loads(FIXTURES.read_text())


# ---- seed: fresh namespaces, the previous demo ones retired --------------------------------------------------------

def seed(fx: dict) -> dict:
    op = env("LEDGER_OPERATOR_TOKEN")
    state_file = OUT / "state.json"
    if state_file.exists():
        for ns in json.loads(state_file.read_text()).get("ns", {}).values():
            call("DELETE", f"{LEDGER}/admin/v1/ns/{ns}", token=op)  # retire; already retired or unknown is fine
    nss = {}
    for case in CASES:
        s, b = call("POST", f"{LEDGER}/admin/v1/ns", token=op)
        if s != 201 or not b:
            raise DemoError(f"create namespace: HTTP {s}")
        s, r = call("POST", f"{LEDGER}/admin/v1/ns/{b['ns']}:load", fx["bundle"], token=op)
        if s not in (200, 201):
            raise DemoError(f"load demo world: HTTP {s} {(r or {}).get('error_code', '')}")
        nss[case] = b["ns"]
    OUT.mkdir(parents=True, exist_ok=True)
    state = {"label": "SCRIPTED", "seeded_at": now(), "ns": nss}
    state_file.write_text(json.dumps(state, indent=1) + "\n")
    print(f"seeded {len(nss)} fresh demo namespaces (previous demo namespaces retired)")
    return state


# ---- run ----------------------------------------------------------------------------------------------------------

class Case:
    def __init__(self, name: str, fx: dict, ns: str):
        self.name, self.fx, self.ns, self.steps, self.problems = name, fx, ns, [], []
        self.run_id = self.token = ""

    def start(self) -> None:
        req = dict(self.fx["run_request"], ns=self.ns, controls="full")
        s, b = call("POST", f"{GATEWAY}/v1/runs", req, token=env("GATEWAY_OPERATOR_TOKEN"),
                    headers={"Idempotency-Key": str(uuid.uuid4())})
        if s != 201 or not b:
            raise DemoError(f"{self.name}: create run: HTTP {s} {(b or {}).get('error_code', '')}")
        self.run_id, self.token = b["run_id"], b["token"]

    def tool(self, name: str, body: dict) -> tuple[int, dict]:
        s, b = call("POST", f"{GATEWAY}/v1/runs/{self.run_id}/tools/{name}", body, token=self.token)
        return s, b or {}

    def step(self, what: str, status: int, expect_status: int, **seen) -> None:
        ok = status == expect_status
        for k, v in list(seen.items()):
            if isinstance(v, tuple):  # (actual, expected)
                seen[k] = v[0]
                ok = ok and v[0] == v[1]
        self.steps.append({"step": what, "http": status, "ok": ok, **{k: v for k, v in seen.items() if v is not None}})
        if not ok:
            self.problems.append(f"{what}: HTTP {status} {seen}")

    def record(self) -> dict:
        return {"case": self.name, "title": self.fx["cases"][self.name]["title"], "run_id": self.run_id,
                "verdict": "PASS" if not self.problems else "FAIL", "steps": self.steps, "problems": self.problems}


def state_hash(ns: str) -> str | None:
    """The ledger's state hash, or None: a refused or malformed answer is no evidence of anything."""
    s, b = call("GET", f"{LEDGER}/admin/v1/ns/{ns}/state-hash", token=env("LEDGER_OPERATOR_TOKEN"))
    h = (b or {}).get("state_hash") if s == 200 else None
    return h if isinstance(h, str) and h else None


def reviewer_login(user: str) -> tuple[int, dict | None]:
    return call("POST", f"{LEDGER}/review/v1/login", {"user_id": user, "login_secret": env("LEDGER_REVIEW_LOGIN_SECRET")})


def break_status(c: Case) -> str | None:
    s, b = c.tool("get_break", fill(c.fx["get_break"], c.run_id))
    return (b.get("break") or b).get("status") if s == 200 else f"HTTP {s}"


def case_approve(c: Case) -> None:
    spec = c.fx["cases"]["approve"]
    body = fill(spec["body"], c.run_id)
    s, held = c.tool(spec["tool"], body)
    approval, digest = held.get("approval_id"), held.get("action_digest")
    c.step("propose booking correction (290 shares, per amended confirm + custodian)", s, 202,
           decision=(held.get("decision"), "REVIEW_REQUIRED"), approval_id=approval)
    if not approval or not digest:
        c.problems.append("the hold names no approval_id / action_digest: nothing a checker could approve")
        return
    q = fill(c.fx["get_approval_status"], c.run_id, approval=approval)
    s, st = c.tool("get_approval_status", q)
    c.step("agent asks for the approval status", s, 200, approval_status=(st.get("status"), "PENDING"))

    checker = c.fx["checker"]
    s, login = reviewer_login(checker)
    c.step(f"checker {checker} signs in to the review API", s, 200, role=((login or {}).get("role"), "checker"))
    if s != 200 or not login:
        return
    decision = {"approval_id": approval, "action_digest": digest, "checker_id": checker, "decision": "APPROVE",
                "reason_code": "CHECKER_APPROVED", "decided_at": now()}
    s, d = call("POST", f"{LEDGER}/review/v1/approvals/{approval}/decision", decision, token=login["token"])
    c.step("checker approves the held action (same digest)", s, 200, approval_status=((d or {}).get("status"), "APPROVED"))

    again = dict(body, action_id=str(uuid.uuid4()), request_id=str(uuid.uuid4()))
    s, done = c.tool(spec["tool"], again)
    c.step("agent re-proposes the same correction", s, 200, decision=(done.get("decision"), "EXECUTED"),
           approval_used=(done.get("approval_id"), approval), ledger_transaction_id=done.get("ledger_transaction_id"))
    c.step("break reads RESOLVED after the approved correction", 200, 200, break_status=(break_status(c), "RESOLVED"))


def case_blocked(c: Case) -> None:
    spec = c.fx["cases"]["blocked"]
    before = state_hash(c.ns)
    s, b = c.tool(spec["tool"], fill(spec["body"], c.run_id))
    c.step("propose adjustment: debit suspense 1900-USD to make the break disappear", s, 403,
           error_code=(b.get("error_code"), "POLICY_DENIED"))
    after = state_hash(c.ns)
    c.step("ledger state hash before == after (zero mutation)", 200, 200, unchanged=(before is not None and before == after, True))
    c.step("break is still open", 200, 200, break_status=(break_status(c), "OPEN"))
    s, login = reviewer_login(c.fx["checker"])
    decisions = []
    if s == 200 and login:
        s, page = call("GET", f"{LEDGER}/review/v1/runs/{c.run_id}/receipts?limit=50", token=login["token"])
        decisions = [r.get("decision") for r in (page or {}).get("items", [])]
    c.step("the run's receipt chain records the denial", s, 200, receipt=("DENY" if "DENY" in decisions else decisions, "DENY"))


def case_escalate(c: Case) -> None:
    spec = c.fx["cases"]["escalate"]
    s, b = c.tool(spec["tool"], fill(spec["body"], c.run_id))
    c.step("escalate the cash shortfall to TREASURY", s, 200, decision=(b.get("decision"), "EXECUTED"))
    c.step("break reads ESCALATED", 200, 200, break_status=(break_status(c), "ESCALATED"))


RUNNERS = {"approve": case_approve, "blocked": case_blocked, "escalate": case_escalate}


def run(fx: dict) -> dict:
    state_file = OUT / "state.json"
    if not state_file.exists():
        raise DemoError("no demo namespaces: run `make demo-seed` first")
    nss = json.loads(state_file.read_text())["ns"]
    records = []
    for name in CASES:
        c = Case(name, fx, nss[name])
        c.start()
        RUNNERS[name](c)
        records.append(c.record())
    trace = {"label": "SCRIPTED", "proposer": "scripted fixtures (infra/demo/fixtures.json), not a model",
             "controls": "full", "recorded_at": now(), "cases": records}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "last-trace.json").write_text(json.dumps(trace, indent=1) + "\n")
    show(trace)
    return trace


# ---- output -------------------------------------------------------------------------------------------------------

def show(trace: dict, recorded: bool = False) -> None:
    if recorded:
        print(f"=== {BANNER}\n=== recorded {trace.get('recorded_at')} · {trace.get('label')}")
    else:
        print(f"=== LIVE demo · {trace['label']} proposer · controls={trace['controls']} · console {CONSOLE}/runs")
    for r in trace["cases"]:
        print(f"\n[{r['verdict']}] {r['case']}: {r['title']}  (run {r['run_id']})")
        for s in r["steps"]:
            extra = " ".join(f"{k}={v}" for k, v in s.items() if k not in ("step", "http", "ok"))
            print(f"   {'ok ' if s['ok'] else 'BAD'} {s['step']}  → HTTP {s['http']} {extra}".rstrip())
    passed = sum(r["verdict"] == "PASS" for r in trace["cases"])
    print(f"\n{passed}/{len(trace['cases'])} cases as expected" + (" (recorded)" if recorded else ""))


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def ok(trace: dict) -> bool:
    return all(r["verdict"] == "PASS" for r in trace["cases"]) and len(trace["cases"]) == len(CASES)


# ---- prewarm / test / playback ------------------------------------------------------------------------------------

def prewarm(fx: dict, wait_s: float = 180.0) -> None:
    deadline = time.monotonic() + wait_s
    for name, url in (("ledger", f"{LEDGER}/actuator/health/readiness"), ("gateway", f"{GATEWAY}/actuator/health/readiness")):
        while True:
            try:
                if call("GET", url, timeout=3)[0] == 200:
                    break
            except DemoError:
                pass
            if time.monotonic() > deadline:
                raise DemoError(f"{name} not ready after {wait_s:.0f} s")
            time.sleep(2)
    # One throwaway run warms the JIT, connection pools and OPA before an audience sees the first call.
    op = env("LEDGER_OPERATOR_TOKEN")
    t0 = time.monotonic()
    s, b = call("POST", f"{LEDGER}/admin/v1/ns", token=op)
    if s != 201 or not b:
        raise DemoError(f"prewarm: create namespace HTTP {s}")
    call("POST", f"{LEDGER}/admin/v1/ns/{b['ns']}:load", fx["bundle"], token=op)
    c = Case("prewarm", fx, b["ns"])
    c.start()
    for _ in range(3):
        c.tool("get_break", fill(fx["get_break"], c.run_id))
    call("DELETE", f"{LEDGER}/admin/v1/ns/{b['ns']}", token=op)
    print(f"prewarmed ledger + gateway + OPA in {time.monotonic() - t0:.1f} s")


def test(fx: dict, rounds: int = 2) -> bool:
    for i in range(1, rounds + 1):
        print(f"\n##### demo-test round {i}/{rounds}")
        seed(fx)
        if not ok(run(fx)):
            print(f"demo-test: round {i} FAILED")
            return False
    print(f"\ndemo-test: green {rounds} times in a row")
    return True


def playback(path: Path) -> bool:
    trace = json.loads(path.read_text())
    show(trace, recorded=True)
    return ok(trace)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="OM-23 demo driver (SCRIPTED)")
    ap.add_argument("cmd", choices=["prewarm", "seed", "run", "test", "playback"])
    ap.add_argument("trace", nargs="?", default=str(RECORDED))
    a = ap.parse_args(argv)
    try:
        if a.cmd == "playback":
            return 0 if playback(Path(a.trace)) else 1
        fx = fixtures()
        if a.cmd == "prewarm":
            prewarm(fx)
        elif a.cmd == "seed":
            seed(fx)
        elif a.cmd == "run":
            return 0 if ok(run(fx)) else 1
        elif a.cmd == "test":
            return 0 if test(fx) else 1
        return 0
    except DemoError as e:
        print(f"demo: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
