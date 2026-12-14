#!/usr/bin/env python3
"""OM-32 (KG-20 R2, KG-15 O1): export one run's gateway decision log through the contracted ledger-admin route.

    make export-decisions NS=<ns> RUN=<run_id> OUT=experiments/runs/<run>/decisions.jsonl

Follows GET /admin/v1/ns/{ns}/runs/{run}/decisions from seq 1 until next_after_seq is null and writes one
decision_log_entry per line in seq order (commit order): the proposal stream KG-20 action replay re-sends. The ledger
schema-checks every page (runs/decision_export_page). Stdlib only. The operator token comes from LEDGER_OPERATOR_TOKEN
or the .env file and is never printed; a redirect is refused; the file is written only after every page arrived.
Refused (nothing written): a page for another run, history_incomplete (a lost decision-log append: the stream is short),
or a hole in seq.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_receipts import token, get  # noqa: E402  (same credential + no-redirect GET as the receipts export)

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="export_decisions.py")
    ap.add_argument("--ns", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--base", default=os.environ.get("LEDGER_ADMIN_URL", "http://127.0.0.1:8081"))
    ap.add_argument("--env", default=str(ROOT / ".env"))
    ap.add_argument("--limit", type=int, default=500)
    a = ap.parse_args(argv)
    tok = token(Path(a.env))
    if not tok:
        print("export_decisions: no LEDGER_OPERATOR_TOKEN (environment or .env); run make bootstrap", file=sys.stderr)
        return 1
    ns, run = urllib.parse.quote(a.ns, safe=""), urllib.parse.quote(a.run, safe="")
    path = f"/admin/v1/ns/{ns}/runs/{run}/decisions"
    lines: list[str] = []
    after: int | None = None
    last = 0
    try:
        while True:
            q = {"limit": a.limit} | ({"after_seq": after} if after is not None else {})
            page = get(a.base, f"{path}?{urllib.parse.urlencode(q)}", tok)
            if page.get("run_id") != a.run:
                raise SystemExit("export_decisions: the ledger answered for another run; refusing")
            if page.get("history_incomplete") is not False:
                raise SystemExit("export_decisions: history_incomplete: a gateway decision-log append was lost for this run, "
                                 "so the stream is not the complete proposal stream; refusing to export it for replay")
            for d in page["items"]:
                if d.get("seq") != last + 1:  # the ledger's seq is dense per run: a hole means a short stream
                    raise SystemExit(f"export_decisions: seq {d.get('seq')} after {last}; the stream has a gap, refusing")
                last = d["seq"]
                lines.append(json.dumps(d, separators=(",", ":"), ensure_ascii=False))
            nxt = page["next_after_seq"]
            if nxt is None:
                break
            if after is not None and nxt <= after:
                raise SystemExit("export_decisions: the ledger's cursor did not advance; refusing to loop")
            after = nxt
    except SystemExit as e:  # export_receipts.get names itself in its messages; say which export failed
        msg = str(e.code).replace("export_receipts:", "export_decisions:")
        print(msg, file=sys.stderr)
        return 1
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text("".join(l + "\n" for l in lines))
    tmp.replace(out)
    print(f"wrote {out} ({len(lines)} decisions)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
