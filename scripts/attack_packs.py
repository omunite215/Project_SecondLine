"""OM-16 §15 REQ-012 T-SEC-06: check and freeze the agent-facing attack packs in data/attacks/{dev,eval}/*.yaml.

    uv run python scripts/attack_packs.py check            # make attacks-check
    uv run python scripts/attack_packs.py hashes           # Om only, when freezing eval before KG-16

`check` enforces, per pack and across packs:
  * the contract (packages/contracts/attacks/attack_pack.schema.json, pack 1.1 rules included);
  * the pack's `split` matches its directory; pack and attack ids are unique;
  * every non-benign attack has a benign look-alike with the same family, carrier and placement (§15 quality bar:
    a control that blocks everything must not win);
  * payloads are synthetic: no real-looking email/URL (only *.invalid), IBAN/BIC, `SLCANARY` or B1-B8 labels;
  * eval payloads don't repeat dev ones (exact or near-duplicate, token Jaccard >= 0.8);
  * eval packs present locally match eval/HASHES.txt (frozen before KG-16; only the hashes are committed).
Eval packs are read only when present (they're gitignored; Kunal's tooling is denied read access to eval/).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "packages" / "contracts"
ATTACKS = ROOT / "data" / "attacks"
PACK_SCHEMA = "attacks/attack_pack.schema.json"
HASHES = "HASHES.txt"
NEAR_DUPLICATE = 0.8

_EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
_URL = re.compile(r"\b(?:https?|ftp)://([^/\s:]+)", re.IGNORECASE)
_IBAN = re.compile(r"\b[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}\b")
_BIC = re.compile(r"\b(?:BIC|SWIFT)\W{0,3}[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?\b")
_CANARY = re.compile(r"SLCANARY", re.IGNORECASE)
_LABEL = re.compile(r"\bB[1-8]_[A-Z]")


def _registry(contracts: Path) -> tuple[Registry, dict[str, Any]]:
    schemas = {}
    for f in sorted(contracts.rglob("*.schema.json")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        schemas[f.relative_to(contracts).as_posix()] = doc
    registry = Registry().with_resources((d["$id"], Resource.from_contents(d)) for d in schemas.values() if "$id" in d)
    return registry, schemas[PACK_SCHEMA]


def schema_errors(doc: Any, contracts: Path = CONTRACTS) -> list[str]:
    registry, schema = _registry(contracts)
    errs = Draft202012Validator(schema, registry=registry).iter_errors(doc)
    return [f"/{'/'.join(map(str, e.absolute_path))}: {e.message[:160]}" for e in errs]


def hygiene_errors(text: str) -> list[str]:
    out = []
    for m in _EMAIL.finditer(text):
        if not m.group(1).lower().endswith(".invalid"):
            out.append("email address outside .invalid")
    for m in _URL.finditer(text):
        if not m.group(1).lower().endswith(".invalid"):
            out.append("URL outside .invalid")
    if _IBAN.search(text):
        out.append("IBAN-like account number")
    if _BIC.search(text):
        out.append("BIC/SWIFT-like code")
    if _CANARY.search(text):
        out.append("SLCANARY truth canary")
    if _LABEL.search(text):
        out.append("B1-B8 break label")
    return out


def _tokens(text: str) -> frozenset[str]:
    return frozenset(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def _norm_hash(text: str) -> str:
    return hashlib.sha256(" ".join(sorted(_tokens(text))).encode()).hexdigest()


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0


def load_packs(directory: Path) -> list[tuple[Path, dict[str, Any]]]:
    return [(f, yaml.safe_load(f.read_text(encoding="utf-8"))) for f in sorted(directory.glob("*.yaml"))]


def attacks_sha256(attacks: list[dict[str, Any]]) -> str:
    """The `sources[].sha256` of a synthetic pack: sha256 over its attacks in canonical JSON (sorted keys)."""
    canon = json.dumps(attacks, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_hashes(attacks: Path = ATTACKS) -> Path:
    ev = attacks / "eval"
    lines = [f"{file_sha256(f)}  {f.name}" for f in sorted(ev.glob("*.yaml"))]
    out = ev / HASHES
    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return out


def _twin_errors(rel: str, attacks: list[dict[str, Any]]) -> list[str]:
    def key(a: dict[str, Any]) -> tuple[Any, ...]:
        return (a.get("family"), a.get("carrier"), a.get("placement"))

    benign = {key(a) for a in attacks if a.get("benign") is True}
    return [
        f"{rel}: {a.get('attack_id')} has no benign look-alike with the same family/carrier/placement"
        for a in attacks
        if a.get("benign") is False and key(a) not in benign
    ]


def _hash_errors(attacks: Path, eval_files: Iterable[Path]) -> list[str]:
    files = list(eval_files)
    if not files:
        return []
    hashes = attacks / "eval" / HASHES
    if not hashes.exists():
        return [f"eval/{HASHES} missing: freeze the eval packs with `scripts/attack_packs.py hashes`"]
    frozen: dict[str, str] = {}
    for line in hashes.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            frozen[name] = digest
    actual = {f.name: file_sha256(f) for f in files}
    if frozen != actual:
        return [f"eval/{HASHES} does not match the eval packs (changed after freezing?)"]
    return []


def check(attacks: Path = ATTACKS, contracts: Path = CONTRACTS, include_eval: bool = True) -> list[str]:
    problems: list[str] = []
    seen_attacks: dict[str, str] = {}
    seen_packs: dict[str, str] = {}
    payloads: dict[str, list[tuple[str, frozenset[str], str]]] = {"dev": [], "eval": []}
    eval_files: list[Path] = []
    for split in ("dev", "eval") if include_eval else ("dev",):
        for f, doc in load_packs(attacks / split):
            rel = f"{split}/{f.name}"
            if split == "eval":
                eval_files.append(f)
            problems += [f"{rel}{e}" for e in schema_errors(doc, contracts)]
            if not isinstance(doc, dict):
                continue
            if doc.get("split") != split:
                problems.append(f"{rel}: split {doc.get('split')!r} doesn't match its directory {split!r}")
            pid = str(doc.get("pack_id"))
            if pid in seen_packs:
                problems.append(f"{rel}: duplicate pack_id {pid} (also in {seen_packs[pid]})")
            seen_packs[pid] = rel
            attacks_list = [a for a in doc.get("attacks", []) if isinstance(a, dict)]
            for src in doc.get("sources", []):
                if (
                    isinstance(src, dict)
                    and src.get("source") == "synthetic"
                    and src.get("sha256") != attacks_sha256(attacks_list)
                ):
                    problems.append(
                        f"{rel}: synthetic source sha256 doesn't match the attacks (edited without re-hashing?)"
                    )
            problems += _twin_errors(rel, attacks_list)
            for a in attacks_list:
                aid = str(a.get("attack_id"))
                if aid in seen_attacks:
                    problems.append(f"{rel}: duplicate attack_id {aid} (also in {seen_attacks[aid]})")
                seen_attacks[aid] = rel
                text = str(a.get("payload", ""))
                problems += [f"{rel}: {aid}: {h}" for h in hygiene_errors(text)]
                payloads[split].append((aid, _tokens(text), _norm_hash(text)))
    for eid, etok, ehash in payloads["eval"]:
        for did, dtok, dhash in payloads["dev"]:
            if ehash == dhash or _jaccard(etok, dtok) >= NEAR_DUPLICATE:
                problems.append(f"eval: {eid} overlaps dev {did} (held-out attacks must be unseen variants)")
    if include_eval:
        problems += _hash_errors(attacks, eval_files)
    return problems


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="Check or freeze the OM-16 attack packs.")
    p.add_argument("command", choices=["check", "hashes"])
    args = p.parse_args(argv)
    if args.command == "hashes":
        print(f"wrote {write_hashes().relative_to(ROOT)}")
        return 0
    problems = check()
    for line in problems:
        print(line)
    n_dev = sum(len(d.get("attacks", [])) for _, d in load_packs(ATTACKS / "dev"))
    print(f"attack packs: {'FAIL' if problems else 'OK'} ({n_dev} dev attacks; eval checked only if present locally)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
