#!/usr/bin/env python3
"""KG-10 S4: write experiments/manifests/serving.json for one serving session (stdlib only): an Explorer vLLM job,
or (Explorer down since 2026-12-13; Kunal signed #173) a hosted open-weight API, `--hosted`.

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
# Kunal's #173 sign-off: an immutable model revision/date only; a moving alias could be re-pointed under the study.
MUTABLE_ALIAS = re.compile(r"(?i)(^|[\W_])(latest|stable|current|default|preview)($|[\W_])")


def refuse_mutable(field: str, value: str) -> None:
    if MUTABLE_ALIAS.search(value):
        raise ValueError(f"{field} {value!r} is a mutable alias; pin an immutable revision")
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
    refuse_mutable("MODEL", out["MODEL"])
    refuse_mutable("REVISION", out["REVISION"])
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
        "label": "VERIFY (copied from the Explorer job; not independently checked)",
        "model": f["MODEL"],
        "weights_revision": f["REVISION"],
        "tool_call_parser": f["PARSER"],
        "image": {"path": f["SIF"], "sha256": sif_sha256},
        "slurm": {"job_id": m.group(2), "node": m.group(1), "partition": f["partition"], "gres": f["gres"]},
        "vllm": {"max_model_len": f["max_model_len"], "seed": f["seed"]},
        "served_model_ids": served,
    }


def build_hosted(model: str, revision: str, provider: str, models: dict[str, object], recorded: dict[str, str]) -> dict[str, object]:
    """Hosted open-weight serving manifest: model + immutable revision, the provider's /v1/models listing, and the
    settings the bake-off records (sampling, seed support, max context, tool-call mode). Fails closed."""
    if not model or not revision or not provider:
        raise ValueError("hosted manifest needs --model, --revision and --provider")
    refuse_mutable("model", model)
    refuse_mutable("revision", revision)
    missing = [k for k in ("sampling", "seed_support", "max_context", "tool_call_mode") if not recorded.get(k)]
    if missing:
        raise ValueError(f"hosted manifest must record {missing}")
    served = [str(d.get("id")) for d in models.get("data", []) if isinstance(d, dict)]  # type: ignore[union-attr]
    if model not in served:
        raise ValueError(f"provider serves {served}, not {model}")
    return {
        "manifest": "sl-serving/1",
        "label": "VERIFY (hosted provider listing; not independently checked)",
        "stack": "hosted-openweight",
        "provider": provider,
        "model": model,
        "model_revision": revision,
        "recorded": {k: recorded[k] for k in sorted(recorded)},
        "served_model_ids": served,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="serving_manifest")
    ap.add_argument("--sbatch", default="infra/hpc/vllm.sbatch")
    ap.add_argument("--job-log")
    ap.add_argument("--models-json", required=True)
    ap.add_argument("--sif-sha256")
    ap.add_argument("--out", default="experiments/manifests/serving.json")
    ap.add_argument("--hosted", action="store_true", help="hosted open-weight API (Explorer down; ADR-023)")
    ap.add_argument("--model", default="")
    ap.add_argument("--revision", default="")
    ap.add_argument("--provider", default="")
    ap.add_argument("--record", action="append", default=[], metavar="KEY=VALUE",
                    help="sampling=…, seed_support=…, max_context=…, tool_call_mode=… (hosted)")
    a = ap.parse_args(argv)
    try:
        if a.hosted:
            recorded = dict(kv.split("=", 1) for kv in a.record if "=" in kv)
            doc = build_hosted(a.model, a.revision, a.provider,
                               json.loads(Path(a.models_json).read_text(encoding="utf-8")), recorded)
        elif not a.job_log or not a.sif_sha256:
            raise ValueError("Explorer mode needs --job-log and --sif-sha256")
        else:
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
