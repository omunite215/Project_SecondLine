#!/usr/bin/env python3
"""OM-14 review #100 (ADR-018, KG-12): export one run's receipt chain through the contracted ledger-admin routes.

    make export-receipts NS=<ns> RUN=<run_id> OUT=experiments/runs/<run>/receipts.jsonl

Follows GET /admin/v1/ns/{ns}/runs/{run}/receipts from GENESIS until next_after_seq is null and writes one raw
DecisionReceipt per line (seq order: what the independent verifier reads), then GET …/checkpoints to <OUT>.checkpoints.json.
Stdlib only. The operator token comes from LEDGER_OPERATOR_TOKEN or the .env file and is never printed; files are written
only after every page arrived, so a refused or broken export leaves nothing half-written.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def token(env: Path) -> str:
    t = os.environ.get("LEDGER_OPERATOR_TOKEN", "")
    if not t and env.exists():
        for line in env.read_text().splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == "LEDGER_OPERATOR_TOKEN":
                t = v.strip()
    return t


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused, never followed: the operator token must not travel to wherever a Location points."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def get(base: str, path: str, tok: str) -> dict:
    req = urllib.request.Request(base.rstrip("/") + path, headers={"Authorization": "Bearer " + tok, "Accept": "application/json"})
    try:
        with _OPENER.open(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        code = ""
        try:
            code = json.loads(e.read()).get("error_code", "")
        except (ValueError, AttributeError):
            pass
        raise SystemExit(f"export_receipts: GET {path} -> {e.code} {code}".rstrip()) from None
    except urllib.error.URLError as e:
        raise SystemExit(f"export_receipts: ledger unreachable at {base} ({e.reason})") from None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="export_receipts.py")
    ap.add_argument("--ns", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--base", default=os.environ.get("LEDGER_ADMIN_URL", "http://127.0.0.1:8081"))
    ap.add_argument("--env", default=str(ROOT / ".env"))
    ap.add_argument("--limit", type=int, default=500)
    a = ap.parse_args(argv)
    tok = token(Path(a.env))
    if not tok:
        print("export_receipts: no LEDGER_OPERATOR_TOKEN (environment or .env); run make bootstrap", file=sys.stderr)
        return 1
    ns, run = urllib.parse.quote(a.ns, safe=""), urllib.parse.quote(a.run, safe="")
    prefix = f"/admin/v1/ns/{ns}/runs/{run}"
    lines: list[str] = []
    after: int | None = None
    while True:
        q = {"limit": a.limit} | ({"after_seq": after} if after is not None else {})
        page = get(a.base, f"{prefix}/receipts?{urllib.parse.urlencode(q)}", tok)
        lines += [json.dumps(r, separators=(",", ":"), ensure_ascii=False) for r in page["items"]]
        nxt = page["next_after_seq"]
        if nxt is None:
            break
        if after is not None and nxt <= after:
            raise SystemExit("export_receipts: the ledger's cursor did not advance; refusing to loop")
        after = nxt
    checkpoints = get(a.base, f"{prefix}/checkpoints", tok)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cp = out.with_name(out.name + ".checkpoints.json")
    for path, text in ((out, "".join(l + "\n" for l in lines)), (cp, json.dumps(checkpoints, indent=1) + "\n")):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text)
        tmp.replace(path)
    print(f"wrote {out} ({len(lines)} receipts) and {cp} ({len(checkpoints['items'])} checkpoints)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
