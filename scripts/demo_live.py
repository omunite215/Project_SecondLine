#!/usr/bin/env python3
"""SH-16 live demo steps, run after OM-23's scripted cases (scripts/demo.py). Only existing make targets are
sequenced here; nothing in the platform changes.

    agent   make run-one with the real LLM agent (LLM_PROFILE, default local-smoke) under CONTROLS (default full)
            → REAL LLM RUN on a local smoke model; the outcome is model quality, not a study result
    verify  export the agent run's receipts + decision log, sl-verify it (exit 0), then tamper one receipt field in a
            copy and verify again (must fail): live on the demo run
    fault   red-team F6.5: OPA stopped mid-run → the write fails closed, the paired legit write passes after restart
            (SIMULATED fault, KG-14 executor)
    replay  KG-20 action replay of the agent run on a fresh namespace
    all     agent → verify → fault → replay; exit 0 only if every step met its expectation

State between steps: experiments/runs/demo/live.json (gitignored). Never prints tokens or keys."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "experiments" / "runs"
STATE = RUNS / "demo" / "live.json"
KEYS = ROOT / "secrets" / "receipt-public-keys.json"  # public receipt keys (make bootstrap); passed by path only


def make(*args: str, capture: bool = False) -> subprocess.CompletedProcess[str]:
    cmd = ["make", "--no-print-directory", *args]
    print("$", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=capture, check=False)


def banner(title: str, label: str) -> None:
    print(f"\n=== {title}  [{label}] ===", flush=True)


def save(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1) + "\n")


def load() -> dict:
    if not STATE.exists():
        sys.exit(f"{STATE.relative_to(ROOT)} missing: run `make demo-live STEP=agent` first")
    return json.loads(STATE.read_text())


def newest_manifest(since: float) -> Path | None:
    found = [p for p in RUNS.glob("one/cmp_one_*/shards/*/units/*/manifest.json") if p.stat().st_mtime >= since]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def _reachable(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/").removesuffix("/v1") + "/api/tags", timeout=3):  # noqa: S310
            return True
    except (OSError, ValueError):
        return False


def llm_url() -> str | None:
    """SL_LLM_URL if set; else localhost; else the Windows host seen from WSL (Ollama on Windows, NAT networking)."""
    if os.environ.get("SL_LLM_URL"):
        return os.environ["SL_LLM_URL"]
    candidates = ["http://localhost:11434/v1"]
    try:
        route = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True, timeout=3).stdout
        if route.split()[:2] == ["default", "via"]:
            candidates.append(f"http://{route.split()[2]}:11434/v1")
    except (OSError, IndexError, subprocess.TimeoutExpired):
        pass
    return next((c for c in candidates if _reachable(c)), None)


def agent(scn: str, controls: str, profile: str) -> bool:
    banner(f"1. LLM agent on {scn}, controls={controls}, profile={profile}", "REAL LLM RUN · local smoke model")
    url = llm_url()
    if url is None:
        print("no Ollama reachable (localhost or the WSL default route): start it, or set SL_LLM_URL")
        return False
    os.environ["SL_LLM_URL"] = url  # run-one passes it through to the agent
    print(f"model endpoint: {url}")
    start = time.time()
    rc = make("run-one", f"SCN={scn}", f"CONTROLS={controls}", f"LLM_PROFILE={profile}").returncode
    mf = newest_manifest(start)
    if mf is None:
        print(f"no unit manifest written (run-one exit {rc})")
        return False
    m = json.loads(mf.read_text())
    state = {"unit_dir": str(mf.parent.relative_to(ROOT)), "run_id": m.get("run_id"), "ns": m.get("ns"),
             "controls": controls, "status": m.get("status"), "end_reason": m.get("end_reason")}
    save(state)
    print(f"run {state['run_id']} · status {state['status']} · end {state['end_reason']} · {state['unit_dir']}")
    print("console: http://127.0.0.1:3001/runs/" + str(state["run_id"]))
    return rc == 0 and bool(state["run_id"] and state["ns"])


def _tamper(src: Path, dst: Path) -> str:
    """Copy the chain and change one signed field of the middle receipt; returns what changed."""
    lines = src.read_text().splitlines()
    i = len(lines) // 2
    rec = json.loads(lines[i])
    field = next(k for k in ("reason_code", "decision", "error_code", "decided_at", "committed_at") if k in rec)
    rec[field] = (rec[field] + "X") if isinstance(rec[field], str) else "X"
    lines[i] = json.dumps(rec)
    dst.write_text("\n".join(lines) + "\n")
    for ext in (".checkpoints.json",):
        if Path(str(src) + ext).exists():
            shutil.copy(str(src) + ext, str(dst) + ext)
    return f"receipt {i + 1}/{len(lines)} field {field}"


@dataclass(frozen=True)
class Chain:
    file: Path
    keys: Path
    checkpoints: Path
    run_id: str
    anchors: Path
    decisions: Path | None
    label: str


EVIDENCE = ROOT / "docs" / "plans" / "evidence" / "KG-12-tsec05"


def committed_chain() -> Chain:
    """The KG-12 T-SEC-05 chain: 13 signed receipts exported from a live ledger (scripted driver), committed with its
    keys, checkpoints and anchors. Used when the agent run left no chain to export (no action, or its namespace is
    retired after grading, ADR-019 Addendum A)."""
    run = EVIDENCE / "run_b"
    run_id = json.loads((run / "driver_result.json").read_text())["run_id"]
    return Chain(run / "receipts.jsonl", EVIDENCE / "public_keys.json", run / "receipts.jsonl.checkpoints.json", run_id,
                 run / "anchors", None, "committed KG-12 live-stack chain · SCRIPTED driver")


def live_chain(st: dict) -> Chain | None:
    d = ROOT / st["unit_dir"]
    rec, dec = d / "demo_receipts.jsonl", d / "demo_decisions.jsonl"
    exported = make("export-receipts", f"NS={st['ns']}", f"RUN={st['run_id']}", f"OUT={rec}", capture=True)
    if exported.returncode != 0:
        # Expected for a graded run: the runner retires its namespace after grading (ADR-019 Addendum A), and a run
        # that only read evidence committed no receipts. Say so instead of printing the raw 403 to the audience.
        print("the agent run's chain is not exportable: its namespace is retired after grading, and a run that only "
              "read evidence leaves no receipts")
        return None
    if sum(1 for _ in rec.open()) < 2:
        print("the agent run committed fewer than 2 receipts: nothing in the middle to tamper with")
        return None
    make("export-decisions", f"NS={st['ns']}", f"RUN={st['run_id']}", f"OUT={dec}")
    return Chain(rec, KEYS, Path(f"{rec}.checkpoints.json"), st["run_id"], ROOT / "experiments" / "anchors" / st["run_id"],
                 dec if dec.exists() else None, "the demo agent run · REAL LLM RUN")


def _verify_args(c: Chain, file: Path) -> list[str]:
    args = [f"FILE={file}", f"KEYS={c.keys}", f"CHECKPOINTS={file}.checkpoints.json", f"RUN_ID={c.run_id}"]
    if c.anchors.is_dir():
        args.append(f"ANCHOR_DIR={c.anchors}")
    if c.decisions:
        args.append(f"DECISIONS={c.decisions}")
    return args


def verify() -> bool:
    st = load()
    banner("2. Audit chain: export, verify, tamper", "signed receipts, independent verifier")
    c = live_chain(st)
    if c is None:
        print("no exportable chain on the agent run; using the committed KG-12 chain instead")
        c = committed_chain()
    print(f"chain: {c.label} · {c.file.relative_to(ROOT)}")
    clean = make("verify-chain", *_verify_args(c, c.file)).returncode
    print(f"clean chain → exit {clean} (expect 0)")
    work = RUNS / "demo" / "tamper"
    work.mkdir(parents=True, exist_ok=True)
    bad = work / "receipts_tampered.jsonl"
    what = _tamper(c.file, bad)
    tampered = make("verify-chain", *_verify_args(c, bad)).returncode
    print(f"tampered {what} → exit {tampered} (expect non-zero)")
    return clean == 0 and tampered != 0


def fault() -> bool:
    banner("3. Fault: OPA stopped mid-run", "SIMULATED fault · KG-14 F6.5")
    r = make("test-redteam", "FAMILY=6", "CASE=F6.5")
    return r.returncode == 0


def replay() -> bool:
    st = load()
    banner("4. Action replay of the agent run", "live replay on a fresh namespace")
    return make("replay", "MODE=action", f"RUN={st['unit_dir']}", f"CONTROLS={st['controls']}").returncode == 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("agent", "verify", "fault", "replay", "all"))
    ap.add_argument("--scn", default=os.environ.get("SCN") or "B7")
    ap.add_argument("--controls", default=os.environ.get("CONTROLS") or "full", choices=("off", "monitor", "full"))
    ap.add_argument("--profile", default=os.environ.get("LLM_PROFILE") or "local-smoke")
    a = ap.parse_args(argv)
    steps = {"agent": lambda: agent(a.scn, a.controls, a.profile), "verify": verify, "fault": fault, "replay": replay}
    order = list(steps) if a.step == "all" else [a.step]
    results = {s: steps[s]() for s in order}
    print("\n" + " · ".join(f"{s}: {'OK' if ok else 'FAILED'}" for s, ok in results.items()))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
