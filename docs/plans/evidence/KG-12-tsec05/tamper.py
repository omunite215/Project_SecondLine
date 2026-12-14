"""Make tampered copies of a live receipt export (dev evidence for KG-12 T-SEC-05). Usage: tamper.py <src dir> <out dir>.
src has receipts.jsonl, receipts.jsonl.checkpoints.json, decisions.jsonl. Each tamper writes <name>.jsonl (+ its
checkpoints file, and decisions when that is what is tampered)."""
import json, shutil, sys
from pathlib import Path

src, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
R = [json.loads(x) for x in (src / "receipts.jsonl").read_text().splitlines() if x.strip()]
CP = json.loads((src / "receipts.jsonl.checkpoints.json").read_text())
last_cp = max(c["count"] for c in CP["items"])


def put(name, receipts, cp=CP):
    (out / f"{name}.jsonl").write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in receipts))
    (out / f"{name}.jsonl.checkpoints.json").write_text(json.dumps(cp))


r = [dict(x) for x in R]; r[2]["issued_at"] = r[2]["issued_at"][:-1] + ".5Z" if "." not in r[2]["issued_at"] else r[2]["issued_at"].replace(".", ".9", 1)
put("modify_valid", r)
r = [dict(x) for x in R]; r[2]["error_code"] = "NOT_A_CODE"; put("modify_invalid", r)
r = [dict(x) for x in R]; r[2], r[3] = r[3], r[2]; put("reorder", r)
r = [dict(x) for x in R]; del r[3]; put("delete_middle", r)
put("drop_deny_tail", [dict(x) for x in R[:last_cp]])
cp = {**CP, "items": [c for c in CP["items"] if c["count"] != last_cp]}; put("drop_checkpoint", [dict(x) for x in R], cp)
r = [dict(x) for x in R]; s = r[1]["signature"]; r[1]["signature"] = s[:-2] + ("AA" if s[-2:] != "AA" else "BB"); put("signature", r)
print(json.dumps({"receipts": len(R), "last_checkpoint": last_cp, "checkpoints": [c["count"] for c in CP["items"]]}))
