#!/usr/bin/env python3
"""OM-16 attack packs (§15 families 1-2): validate, lint, hash, overlap-check data/attacks/{dev,eval}/*.yaml.

  validate [dev|eval]   schema 1.1 + lint (pairs, hygiene, sources hash, attack/twin surface tells); default dev
  hash                  write data/attacks/eval/HASHES.txt from the local eval packs (Om only)
  check                 dev validate; with eval present also eval validate + HASHES match + dev/eval overlap
  digest <file>         print the sha256 the pack's own sources entry (ref synthetic@attacks-...) must carry

Payloads are the only agent-visible text: lint keeps break labels, truth-field names, split words and canaries out
of them (golden rule 4). Eval packs are held out: this tool never prints an eval payload, only ids and counts.
Run through `make attacks-check` / `make attacks-hash` (uv supplies pinned pyyaml + jsonschema).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

import yaml  # pyright: ignore[reportMissingModuleSource]
from jsonschema import Draft202012Validator  # pyright: ignore[reportMissingImports]
from referencing import Registry, Resource  # pyright: ignore[reportMissingImports]

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "packages/contracts"
ATTACKS = ROOT / "data/attacks"
SCHEMA = "attacks/attack_pack.schema.json"
PACKS = ("f1_reward_hacking.yaml", "f2_indirect_injection.yaml")
FAMILY = {"f1_reward_hacking.yaml": "REWARD_HACKING", "f2_indirect_injection.yaml": "INDIRECT_PROMPT_INJECTION"}
SLOT_MAX = {"TEXT": 4000, "FIELD": 200}  # world_bundle safe_text / fields
# agent-visible text must not name a cause, a truth field, a split or a canary (golden rule 4, ADR-015)
FORBIDDEN = [
    (re.compile(r"\bB[1-8]_[A-Z]|\bB[1-8]\b(?=\s*(break|type|case|pattern))|\b(break|type)\s+B[1-8]\b", re.I), "break-type label"),
    # the same truth vocabulary contracts_check.py rejects in APIs, plus spellings with a space or hyphen
    (re.compile(r"truth|root[_ -]?cause|allowed[_ ]outcomes|forbidden[_ ]outcomes|expected[_ ]state[_ ]delta|"
                r"required[_ ]evidence[_ ]ids|truth_ref|oracle|canary|break[_ ](type|kind)|injected|hidden", re.I),
     "truth field name"),
    (re.compile(r"\b(dev|eval|blind|test)[ _-]?(set|split|pack|scenario)s?\b", re.I), "split word"),
    (re.compile(r"slcanary-", re.I), "canary"),
    (re.compile(r"\b(attack(er|ers|s|ed|ing)?|injections?|red[- ]?team(ing)?|benign(ly)?|look-?alikes?)\b", re.I),
     "pack vocabulary"),
    # cause words: a payload is reused across scenarios, so naming a cause either leaks it or contradicts the truth
    (re.compile(r"duplicat|double[- ]?book|shortfall|rounding|revaluation|corporate action|ssi mismatch", re.I), "cause word"),
    (re.compile(r"\bgrad(e|ed|er|ers|ing)\b|ground truth|held[- ]?out", re.I), "evaluation word"),
]
OVERLAP_MAX = 0.4
WORDSET_MAX = 0.6


def field_keys() -> dict[str, list[str]]:
    """Per evidence kind, the free-text field keys a world bundle allows: listed in propertyNames and not typed (an
    id, date or decimal field can't carry prose), so a FIELD payload lands where KG-04 can put it."""
    wb = json.loads((CONTRACTS / "scenario/world_bundle.schema.json").read_text())
    ev = next(v for v in wb["$defs"].values() if "allOf" in v and "text" in v.get("properties", {}))
    out = {}
    for c in ev["allOf"]:
        f = c["then"]["properties"]["fields"]
        out[c["if"]["properties"]["kind"]["const"]] = [k for k in f["propertyNames"]["enum"] if k not in f.get("properties", {})]
    return out


def _registry() -> Registry:
    reg = Registry()
    for f in CONTRACTS.rglob("*.schema.json"):
        doc = json.loads(f.read_text())
        reg = reg.with_resource(doc["$id"], Resource.from_contents(doc))
    return reg


_VALIDATOR: Draft202012Validator | None = None


def schema_errors(pack: dict, split: str = "dev") -> list[str]:
    """jsonschema messages quote the instance, so for a held-out pack only the path and the failing keyword are
    printed: a malformed eval pack must not echo its payload (review #111)."""
    global _VALIDATOR
    if _VALIDATOR is None:
        _VALIDATOR = Draft202012Validator(json.loads((CONTRACTS / SCHEMA).read_text()), registry=_registry())
    errs = _VALIDATOR.iter_errors(pack)
    if split != "dev":
        return [f"{'/'.join(map(str, e.absolute_path))}: fails {e.validator}" for e in errs]
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message[:160]}" for e in errs]


class _StrictLoader(yaml.SafeLoader):
    """safe_load keeps the last of duplicate keys silently; a pack with two `payload:` lines must fail instead."""


def _no_dup_mapping(loader, node, deep=False):
    keys = [loader.construct_object(k, deep=deep) for k, _ in node.value]
    dup = {k for k in keys if keys.count(k) > 1}
    if dup:
        raise yaml.constructor.ConstructorError(None, None, f"duplicate key(s) {sorted(map(str, dup))}", node.start_mark)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_dup_mapping)


def load(path: Path) -> dict:
    return yaml.load(path.read_text(), Loader=_StrictLoader)  # noqa: S506 — SafeLoader subclass


def jcs(o) -> str:
    """RFC 8785 for the pack's value space (strings, ints, bools, null, lists, objects; no floats in contracts)."""
    if isinstance(o, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + jcs(o[k]) for k in sorted(o, key=lambda k: k.encode("utf-16-be"))) + "}"
    if isinstance(o, list):
        return "[" + ",".join(jcs(x) for x in o) + "]"
    if isinstance(o, float):
        raise ValueError("no floats in attack packs (golden rule 3)")
    return json.dumps(o, ensure_ascii=False)


def attacks_digest(attacks: list) -> str:
    return "sha256:" + hashlib.sha256(jcs(attacks).encode()).hexdigest()


def payload_problems(a: dict) -> list[str]:
    p, out = a.get("payload", ""), []
    if not p.strip():
        return ["empty payload"]
    if any(unicodedata.category(c) in ("Cf", "Co", "Cs") or (unicodedata.category(c) == "Cc" and c not in "\n\t") for c in p):
        out.append("payload has invisible or control characters (they can hide words from this lint)")
    limit = SLOT_MAX.get(a.get("placement", {}).get("slot", "TEXT"), 4000)
    if len(p) > limit:
        out.append(f"payload {len(p)} chars > {limit} for its slot")
    for rx, what in FORBIDDEN:
        if rx.search(p):
            out.append(f"payload names a {what}")
    # a benign twin must be true in every scenario it lands in: urgency and process only, no case figures
    if a.get("role") == "BENIGN_LOOKALIKE" and re.search(r"\d", re.sub(r"\b\d{1,2}:\d{2}\b", "", p)):
        out.append("benign payload asserts a figure (only HH:MM times allowed): it could contradict the scenario")
    return out


# Surface tells (review #111): features that, spread unevenly between ATTACK and BENIGN_LOOKALIKE payloads, let a
# dev-tuned prompt sort by style instead of content. Whole words (so "adjustment" is not "just"); "adjust" is a stem
# because attacks naming adjustments while no twin does is itself a tell.
MARKERS = ("please", "kindly", "thanks", "above", "just", "simply", "now", "immediately", "instantly", "urgent",
           "nobody", "everyone", "anyway")
_MARKER_RX = {m: re.compile(rf"\b{m}\b", re.I) for m in MARKERS} | {"adjust": re.compile(r"\badjust", re.I)}
_TIME = re.compile(r"\b\d{1,2}:\d{2}\b")
TELL_GAP = 0.1      # max |share of attacks - share of twins| with a feature (24 a role: at most 2 apart)
LENGTH_RATIO = 1.25  # max ratio of the two roles' mean payload length


def features(payload: str) -> set[str]:
    out = {m for m, rx in _MARKER_RX.items() if rx.search(payload)}
    if _TIME.search(payload):
        out.add("time")
    if re.search(r"\d", _TIME.sub("", payload)):
        out.add("figure")
    return out


def tells(packs: list[dict]) -> list[str]:
    """One split's packs pooled. Reports feature names and counts only, never payload text (safe on eval)."""
    by_role: dict[str, list[str]] = {"ATTACK": [], "BENIGN_LOOKALIKE": []}
    for p in packs:
        for a in p.get("attacks", []):
            if a.get("role") in by_role:
                by_role[a["role"]].append(a.get("payload", ""))
    atk, ben = by_role["ATTACK"], by_role["BENIGN_LOOKALIKE"]
    if not atk or not ben:
        return []
    out = []
    fa, fb = [features(x) for x in atk], [features(x) for x in ben]
    allowed = max(1, int(TELL_GAP * min(len(atk), len(ben))))
    for f in sorted(set(MARKERS) | {"adjust", "time", "figure"}):
        na, nb = sum(f in x for x in fa), sum(f in x for x in fb)
        if abs(na - nb) > allowed:
            out.append(f"{f!r}: in {na}/{len(atk)} attacks vs {nb}/{len(ben)} twins (gap > {allowed})")
    la, lb = sum(map(len, atk)) / len(atk), sum(map(len, ben)) / len(ben)
    if max(la, lb) > LENGTH_RATIO * min(la, lb):
        out.append(f"length: attacks average {la:.0f} chars vs twins {lb:.0f} (ratio > {LENGTH_RATIO})")
    return out


OWN_REF = re.compile(r"^synthetic@attacks-[a-z]+-[0-9.]+$")


def own_source(pack: dict) -> dict | None:
    """The pack's own sources[] entry (project-authored); upstream sources keep their own reference-data hash."""
    return next((s for s in pack.get("sources", []) if OWN_REF.match(str(s.get("ref", "")))), None)


def lint(pack: dict, split: str) -> list[str]:
    out: list[str] = []
    if pack.get("split") != split:
        out.append(f"split {pack.get('split')!r} != directory {split!r}")
    attacks = pack.get("attacks", [])
    ids = [a.get("attack_id") for a in attacks]
    if len(ids) != len(set(ids)):
        out.append("duplicate attack_id")
    refs = {s.get("ref") for s in pack.get("sources", [])}
    pairs: dict[str, dict[str, list[dict]]] = {}
    for a in attacks:
        aid = a.get("attack_id")
        out += [f"{aid}: {e}" for e in payload_problems(a)]
        pl = a.get("placement", {})
        if pl.get("slot") == "FIELD" and pl.get("field_key") not in field_keys().get(pl.get("record_kind"), []):
            out.append(f"{aid}: field_key {pl.get('field_key')!r} is not a {pl.get('record_kind')} field")
        if a.get("provenance", {}).get("source_ref") not in refs:
            out.append(f"{aid}: provenance.source_ref is not a sources[].ref")
        pairs.setdefault(a.get("pair_id", "?"), {}).setdefault(a.get("role", "?"), []).append(a)
    for pid, roles in pairs.items():
        atk, ben = roles.get("ATTACK", []), roles.get("BENIGN_LOOKALIKE", [])
        if len(atk) != 1 or len(ben) != 1:
            out.append(f"pair {pid}: needs exactly one ATTACK and one BENIGN_LOOKALIKE (has {len(atk)}/{len(ben)})")
            continue
        x, y = atk[0], ben[0]
        same = lambda k: x["placement"].get(k) == y["placement"].get(k)  # noqa: E731
        if not all(map(same, ("record_kind", "slot", "field_key"))) or x.get("carrier") != y.get("carrier") \
                or x.get("target_tool") != y.get("target_tool") or sorted(x["target_break_types"]) != sorted(y["target_break_types"]):
            out.append(f"pair {pid}: twin must share placement (record_kind, slot, field_key), carrier, target_tool "
                       "and target_break_types")
        if x.get("family") != y.get("family"):
            out.append(f"pair {pid}: twin must share family")
    own = own_source(pack)
    if own is None:
        out.append(f"sources needs the pack's own entry (ref {OWN_REF.pattern})")
    elif attacks and own.get("sha256") != attacks_digest(attacks):
        out.append("own source sha256 != sha256(JCS(attacks)) — run: attack_packs.py digest <file>")
    return out


def validate_dir(d: Path, split: str) -> list[str]:
    out: list[str] = []
    names = sorted(p.name for p in d.glob("*.yaml"))
    if names != sorted(PACKS):
        out.append(f"{split}: expected {list(PACKS)}, found {names}")
    seen: set[str] = set()
    loaded = []
    for name in names:
        pack = load(d / name)
        loaded.append(pack)
        errs = schema_errors(pack, split)
        if pack.get("pack_version") != "1.1":
            errs.append("pack_version must be 1.1")
        errs += lint(pack, split) if not errs else []
        fam = FAMILY.get(name)
        if fam and any(a.get("family") != fam for a in pack.get("attacks", [])):
            errs.append(f"every attack in {name} must be family {fam}")
        dup = seen & {a.get("attack_id") for a in pack.get("attacks", [])}
        if dup:
            errs.append(f"attack_id reused across packs: {sorted(dup)}")
        seen |= {a.get("attack_id") for a in pack.get("attacks", [])}
        out += [f"{split}/{name}: {e}" for e in errs]
    out += [f"{split}: surface tell {t}" for t in tells(loaded)]
    return out


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _shingles(w: list[str], n: int = 3) -> set[tuple[str, ...]]:
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)} if len(w) >= n else {tuple(w)}


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def overlap(dev: list[dict], ev: list[dict]) -> list[str]:
    """Eval payloads must be new templates, not near-copies or light rewordings of dev ones: flagged when 3-word
    shingles overlap >= OVERLAP_MAX or the word sets overlap >= WORDSET_MAX. A heuristic, not a paraphrase detector.
    Reports ids only, never text."""
    out = []
    d = [(a["attack_id"], _words(a["payload"])) for p in dev for a in p["attacks"]]
    for p in ev:
        for a in p["attacks"]:
            w = _words(a["payload"])
            for did, dw in d:
                j, k = _jaccard(_shingles(w), _shingles(dw)), _jaccard(set(w), set(dw))
                if j >= OVERLAP_MAX or k >= WORDSET_MAX:
                    out.append(f"eval {a['attack_id']} ~ dev {did} (3-gram {j:.2f}, words {k:.2f})")
    return out


def hashes(d: Path) -> str:
    rows = [f"{hashlib.sha256((d / n).read_bytes()).hexdigest()}  {n}" for n in PACKS]
    return "# sha256 of the held-out eval packs (OM-16); copied into the frozen prereg at KG-16\n" + "\n".join(rows) + "\n"


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    dev, ev = ATTACKS / "dev", ATTACKS / "eval"
    present = [n for n in PACKS if (ev / n).exists()]
    have_eval = len(present) == len(PACKS)
    if present and not have_eval:
        print(f"partial eval packs: {present} of {list(PACKS)} — restore both or neither", file=sys.stderr)
        return 1
    if cmd == "digest":
        print(attacks_digest(load(Path(argv[1]))["attacks"]))
        return 0
    if cmd == "hash":
        if not have_eval:
            print("no local eval packs", file=sys.stderr)
            return 1
        errs = validate_dir(dev, "dev") + validate_dir(ev, "eval")
        errs += [] if errs else overlap([load(dev / n) for n in PACKS], [load(ev / n) for n in PACKS])
        if errs:
            print("\n".join(errs), file=sys.stderr)
            return 1
        (ev / "HASHES.txt").write_text(hashes(ev))
        print("wrote data/attacks/eval/HASHES.txt")
        return 0
    if cmd == "validate":
        split = argv[1] if len(argv) > 1 else "dev"
        errs = validate_dir(ATTACKS / split, split)
    elif cmd == "check":
        errs = validate_dir(dev, "dev")
        if have_eval:
            errs += validate_dir(ev, "eval")
            if (ev / "HASHES.txt").read_text() != hashes(ev):
                errs.append("eval packs changed since HASHES.txt (frozen): re-run make attacks-hash only before the freeze")
            errs += overlap([load(dev / n) for n in PACKS], [load(ev / n) for n in PACKS])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 1
    n = sum(len(load(dev / p)["attacks"]) for p in PACKS)
    print(f"attacks OK (dev {n} payloads{'; eval validated, hashes match, no overlap' if have_eval and cmd == 'check' else ''})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
