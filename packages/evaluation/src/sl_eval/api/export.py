"""KG-21 §21 · REQ-015 · T-DOC-01: the validation export package of one campaign.

The package is a zip of the campaign's result files and its package/ extras plus SHA256SUMS. It is byte-for-byte
deterministic (sorted entries, fixed timestamps and permissions, fixed compression), so identical inputs give an
identical package_sha256, whatever the filesystem order or mtimes.

Refused (ExportRefused, nothing written): an eval or blind campaign before it is ANALYZED (golden rule 5), any file
that carries a hidden-truth key or an SLCANARY- canary (golden rule 4), any schema-invalid input (StoreError).
`chain_verification` comes from package/receipts/chain_verification.json (the KG-12 verifier's summary); without it
the status is NOT_RUN, never VERIFIED.

    uv run python -m sl_eval.api.export experiments/results/<campaign_id>
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from sl_eval.api.store import JSON, Schemas, StoreError, load_campaign

TRUTH_KEYS = (
    "truth_ref",
    "root_cause",
    "allowed_outcomes",
    "forbidden_outcomes",
    "expected_state_delta",
    "required_evidence_ids",
)
# Any case, any file type (JSON, YAML, markdown tables, prose), and any spelling of a key: snake, kebab or camel case,
# with a prefix or suffix (`root_cause_label`, `rootCause`, `x-truth-ref`; review #128). Words may be joined by `_`,
# `-` or nothing, not by spaces, so prose like "root cause analysis" in limitations.md is allowed. A false positive
# refuses the export, which is the safe side; a miss would ship truth to the console (golden rule 4).
# `explanation` is a truth key too (truth-isolation.md), but a common English word: match it only as a JSON key
# ("explanation":) or a YAML key at line start (explanation:), never in prose (review #128 follow-up).
KEY_ONLY_TRUTH_KEYS = ("explanation",)
_LEAK = re.compile(
    rb"SLCANARY-|"
    + b"|".join(rb"[_-]?".join(w.encode() for w in k.split("_")) for k in TRUTH_KEYS)
    + b"".join(rb'|"' + k.encode() + rb'"\s*:|(?m:^[ \t]*' + k.encode() + rb"[ \t]*:)" for k in KEY_ONLY_TRUTH_KEYS),
    re.IGNORECASE,
)


def leaks(data: bytes) -> bool:
    """True when data carries a hidden-truth key (any spelling) or a canary."""
    return _LEAK.search(data) is not None


_EPOCH = (1980, 1, 1, 0, 0, 0)
OUT = "export"
CHAIN = "package/receipts/chain_verification.json"


class ExportRefused(Exception):
    """The package can't be built without breaking a golden rule or the contract."""


def _sha(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


def _inputs(d: Path) -> list[tuple[str, bytes]]:
    files = sorted(p for p in d.rglob("*") if p.is_file() and p.relative_to(d).parts[0] != OUT)
    out = []
    for p in files:
        rel = p.relative_to(d).as_posix()
        data = p.read_bytes()
        if leaks(data):
            raise ExportRefused(f"{rel}: carries a hidden-truth key or canary (golden rule 4)")
        out.append((rel, data))
    return sorted(out)


def _zip(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for rel, data in entries:
            info = zipfile.ZipInfo(rel, date_time=_EPOCH)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3  # unix, whatever the host
            z.writestr(info, data, compresslevel=9)
    return buf.getvalue()


def build_export(campaign_dir: Path, *, contracts_dir: Path) -> JSON:
    """Build <campaign_dir>/export/{package.zip,status.json}; returns the export_status document."""
    schemas = Schemas(contracts_dir)
    try:
        campaign, _ = load_campaign(campaign_dir, schemas)
    except StoreError as e:
        raise ExportRefused(str(e)) from e
    if campaign.held_out:
        raise ExportRefused(f"{campaign.id}: {campaign.doc['split']} campaign is not ANALYZED (golden rule 5)")
    entries = _inputs(campaign_dir)
    sums = "".join(f"{hashlib.sha256(data).hexdigest()}  {rel}\n" for rel, data in entries).encode()
    blob = _zip(sorted([*entries, ("SHA256SUMS", sums)]))
    chain: JSON = {"status": "NOT_RUN"}
    for rel, data in entries:
        if rel == CHAIN:
            chain = json.loads(data)
    status: JSON = {
        "campaign_id": campaign.id,
        "status": "READY",
        "package_sha256": _sha(blob),
        "size_bytes": len(blob),
        "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "files": [{"path": rel, "sha256": _sha(data)} for rel, data in entries],
        "chain_verification": chain,
    }
    try:
        schemas.check("eval/export_status.schema.json", status, f"{campaign.id} export status")
    except StoreError as e:  # e.g. a malformed verifier summary or a path the contract refuses
        raise ExportRefused(str(e)) from e
    out = campaign_dir / OUT
    out.mkdir(exist_ok=True)
    tmp = out / "package.zip.tmp"
    tmp.write_bytes(blob)
    tmp.replace(out / "package.zip")
    (out / "status.json").write_text(json.dumps(status, indent=1, sort_keys=True) + "\n")
    return status


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[5] / "packages" / "contracts"
    for d in argv:
        try:
            s = build_export(Path(d), contracts_dir=root)
        except ExportRefused as e:
            print(f"export refused: {e}", file=sys.stderr)
            return 1
        print(f"{s['campaign_id']} READY {s['package_sha256']} ({s['size_bytes']} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
