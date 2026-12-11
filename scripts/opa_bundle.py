"""OM-10: the policy bundle hash every OPA decision returns (`bundle_hash`), so each logged decision names the exact
policy that made it (§8 §12). sha256 over the sorted policy files (path + bytes), excluding secondline/meta/data.json and *_test.rego.

    python3 scripts/opa_bundle.py           # write infra/opa/policies/secondline/meta.json
    python3 scripts/opa_bundle.py --check   # kit-check: fail if meta.json is stale
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "infra" / "opa" / "policies"
META = BUNDLE / "secondline" / "meta" / "data.json"  # → data.secondline.meta (bundle mode)


def bundle_files(bundle: Path = BUNDLE) -> list[Path]:
    return sorted(
        f for f in bundle.rglob("*")
        if f.is_file() and f != META and not f.name.endswith("_test.rego") and (f.suffix in (".rego", ".json") or f.name == ".manifest")
    )


def bundle_hash(bundle: Path = BUNDLE) -> str:
    h = hashlib.sha256()
    for f in bundle_files(bundle):
        h.update(f.relative_to(bundle).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


def meta(bundle: Path = BUNDLE) -> str:
    doc = {"bundle_hash": bundle_hash(bundle), "files": [f.relative_to(bundle).as_posix() for f in bundle_files(bundle)]}
    return json.dumps(doc, indent=1, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    want = meta()
    if "--check" in argv:
        if not META.exists() or META.read_text() != want:
            print("opa bundle: meta.json is stale; run python3 scripts/opa_bundle.py", file=sys.stderr)
            return 1
        print("opa bundle OK")
        return 0
    META.write_text(want)
    print(f"wrote {META.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
