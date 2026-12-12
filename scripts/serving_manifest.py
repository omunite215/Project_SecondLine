#!/usr/bin/env python3
"""KG-10 S4: write experiments/manifests/serving.json for one Explorer vLLM serving session (stdlib only).

Inputs, all copied from Explorer by the account holder's own `make hpc-*` session (no credentials here):
  --sbatch      the filled infra/hpc/vllm.sbatch (MODEL=, REVISION=, SIF=, PARSER= lines)
  --job-log     the job's output (`node=<host> job=<id>` line)
  --models-json `curl http://localhost:8001/v1/models` through the tunnel, saved to a file
  --sif-sha256  `sha256sum` of the SIF, run on Explorer

Fails closed: a placeholder left in the sbatch, a served model id that differs from MODEL, or a malformed
sha256 refuses to write anything.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PLACEHOLDER = re.compile(r"<[^>\n]+>")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def sbatch_fields(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in ("MODEL", "REVISION", "SIF", "PARSER"):
        m = re.search(rf"^{key}=(\S+)", text, re.MULTILINE)
        if not m:
            raise ValueError(f"sbatch has no {key}= line")
        out[key] = m.group(1)
    for key, pat in (("partition", r"^#SBATCH --partition=(\S+)"), ("gres", r"^#SBATCH --gres=(\S+)")):
        m = re.search(pat, text, re.MULTILINE)
        out[key] = m.group(1) if m else ""
    for k, v in out.items():
        if PLACEHOLDER.search(v):
            raise ValueError(f"sbatch {k} is still a placeholder: {v}")
    m = re.search(r"--max-model-len (\d+)", text)
    out["max_model_len"] = m.group(1) if m else ""
    m = re.search(r"--seed (\d+)", text)
    out["seed"] = m.group(1) if m else ""
    return out


def build(sbatch: str, job_log: str, models: dict[str, object], sif_sha256: str) -> dict[str, object]:
    f = sbatch_fields(sbatch)
    if not SHA256.match(sif_sha256):
        raise ValueError("sif sha256 must be 64 lowercase hex characters")
    m = re.search(r"node=(\S+) job=(\S+)", job_log)
    if not m:
        raise ValueError("job log has no 'node=<host> job=<id>' line")
    served = [str(d.get("id")) for d in models.get("data", []) if isinstance(d, dict)]  # type: ignore[union-attr]
    if f["MODEL"] not in served:
        raise ValueError(f"vLLM serves {served}, not {f['MODEL']}")
    return {
        "manifest": "sl-serving/1",
        "label": "VERIFY (copied from the Explorer job; not checked by Claude)",
        "model": f["MODEL"],
        "weights_revision": f["REVISION"],
        "tool_call_parser": f["PARSER"],
        "image": {"path": f["SIF"], "sha256": sif_sha256},
        "slurm": {"job_id": m.group(2), "node": m.group(1), "partition": f["partition"], "gres": f["gres"]},
        "vllm": {"max_model_len": f["max_model_len"], "seed": f["seed"]},
        "served_model_ids": served,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="serving_manifest")
    ap.add_argument("--sbatch", default="infra/hpc/vllm.sbatch")
    ap.add_argument("--job-log", required=True)
    ap.add_argument("--models-json", required=True)
    ap.add_argument("--sif-sha256", required=True)
    ap.add_argument("--out", default="experiments/manifests/serving.json")
    a = ap.parse_args(argv)
    try:
        doc = build(
            Path(a.sbatch).read_text(encoding="utf-8"),
            Path(a.job_log).read_text(encoding="utf-8"),
            json.loads(Path(a.models_json).read_text(encoding="utf-8")),
            a.sif_sha256.strip().lower(),
        )
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"serving_manifest: refusing: {e}", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"serving_manifest: wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
