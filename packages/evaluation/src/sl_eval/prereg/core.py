"""KG-16 freeze tooling: collect (F2) → refuse while anything is unfinished (F4) → write the frozen dir (F1, F8)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date as Date
from datetime import datetime, time
from pathlib import Path
from typing import IO, Any

REPO = Path(__file__).resolve().parents[5]

INPUTS_FILE = "experiments/prereg/freeze.toml"
PREREG = "experiments/prereg/preregistration.md"
FROZEN = "experiments/prereg/frozen"
PROMPTS = "services/agent/src/sl_agent/prompts"
PROMPTS_FROZEN_FILE = "FROZEN.sha256"
PROFILES = "experiments/models/profiles.toml"
POLICY_META = "infra/opa/policies/secondline/meta/data.json"
CONTRACTS_VERSION = "packages/contracts/VERSION"
FACTORY_VERSION = "packages/scenario-factory/src/sl_factory/version.py"
ATTACK_HASHES = "data/attacks/eval/HASHES.txt"
SEALED_MANIFESTS = {"eval": "data/generated/eval/MANIFEST.json", "blind": "data/generated/blind/MANIFEST.json"}
STATS_DIR = "packages/evaluation/src/sl_eval/stats"
UV_LOCK = "uv.lock"
AMENDMENTS = "docs/experiment-amendments.md"

FREEZE_VERSION = "1"
AGENT_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "AI_AGENT")  # same markers as the KG-15 held-out guard
UNFINISHED = re.compile(r"\b(PROPOSED|PLANNED|TODO)\b")
SHA_REF = re.compile(r"^sha256:[0-9a-f]{64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Profile keys that pin a model's identity: when a profile has one, it must be filled in before the freeze.
IDENTITY_KEYS = ("digest", "revision", "image_sha256", "tool_call_parser")
MIN_RESAMPLES = 1000

PlanDigest = Callable[[str], str | None]


@dataclass(frozen=True)
class Problem:
    """One reason the freeze would refuse: which F2 input, and why."""

    input: str
    reason: str

    def __str__(self) -> str:
        return f"{self.input}: {self.reason}"


class FreezeRefused(Exception):
    def __init__(self, reason: str, problems: list[Problem] | None = None) -> None:
        self.problems = problems or []
        detail = "".join(f"\n  - {p}" for p in self.problems)
        super().__init__(reason + detail)


def sha256_ref(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _json_default(value: Any) -> str:
    # TOML gives datetime/date/time objects (e.g. a profile's frozen_at); hash them by their ISO form.
    if isinstance(value, (datetime, Date, time)):
        return value.isoformat()
    raise TypeError(f"not JSON-serialisable in a freeze input: {type(value).__name__}")


def canonical(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_json_default).encode()


def tree_content_hash(folder: Path) -> str:
    """sha256 over (relative path, bytes) of every file under `folder`, sorted. Pins content, not a commit, so it
    survives squash merges and doesn't need git history (Om #137 must-fix 3)."""
    h = hashlib.sha256()
    for p in sorted(
        (q for q in folder.rglob("*") if q.is_file() and "__pycache__" not in q.parts and q.suffix != ".pyc"),
        key=lambda q: q.relative_to(folder).as_posix(),
    ):
        h.update(p.relative_to(folder).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


def agent_session(env: Mapping[str, str] | None = None) -> list[str]:
    e = os.environ if env is None else env
    return [k for k in AGENT_MARKERS if e.get(k)]


def _unfinished_lines(text: str) -> list[int]:
    return [i for i, line in enumerate(text.splitlines(), 1) if UNFINISHED.search(line)]


def _summarise(lines: list[int]) -> str:
    head = ", ".join(map(str, lines[:8]))
    return f"line {head}" + (f" (+{len(lines) - 8} more)" if len(lines) > 8 else "")


# ---- individual inputs (F2 a–i) --------------------------------------------------------------------------------


def prompt_bundle_hash(prompts: Path) -> str:
    """Same algorithm as `sl_agent.prompts.bundle_hash` (P6), re-implemented so the privileged eval package never
    imports agent code; `test_KG_16_prompt_hash_matches_the_agent` pins the two together."""
    h = hashlib.sha256()
    for rel in _prompt_paths(prompts):
        h.update(rel.encode() + b"\0" + (prompts / rel).read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


def _prompt_paths(prompts: Path) -> list[str]:
    return sorted(
        p.relative_to(prompts).as_posix()
        for p in prompts.rglob("*")
        if p.is_file() and p.suffix in (".md", ".txt") and "__pycache__" not in p.parts
    )


def _front_matter_status(text: str) -> str:
    if not text.startswith("---\n"):
        return "PLANNED"
    end = text.find("\n---\n", 4)
    if end < 0:
        return "PLANNED"
    for line in text[4:end].splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "status":
            return value.strip()
    return "PLANNED"


def default_plan_digest(split: str) -> str | None:
    """sha256 of the factory's stratified scenario plan for a split (KG-04 K8–K10). Plans are pure functions of the
    split, so this never reads generated eval/blind output. None while the factory has no plans (KG-04 #57)."""
    try:
        from sl_factory import splits  # type: ignore[attr-defined]  # privileged; plan() lands with KG-04
    except ImportError:
        return None
    plan = getattr(splits, "plan", None)
    if plan is None:
        return None
    slots: list[Any] = [dataclasses.asdict(s) for s in plan(split)]
    if split == "eval" and hasattr(splits, "matched_plan"):
        slots.append({"matched_plan": [dataclasses.asdict(s) for s in splits.matched_plan()]})
    return sha256_ref(canonical(slots))


def _git(root: Path, *args: str) -> str:
    # fixed argv, no shell; `git` from PATH like the KG-15 manifest's git_state
    out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)  # noqa: S603, S607
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f"git {' '.join(args)} failed")
    return out.stdout.strip()


def _section(text: str, heading: str) -> str | None:
    """The markdown section whose heading line contains `heading`, up to the next heading of the same or higher
    level."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+)\s", line)
        if m and heading in line:
            level = len(m.group(1))
            body = [line]
            for nxt in lines[i + 1 :]:
                n = re.match(r"^(#+)\s", nxt)
                if n and len(n.group(1)) <= level:
                    break
                body.append(nxt)
            return "\n".join(body)
    return None


def _signed_by_both(section: str) -> bool:
    s = section.lower()
    return "om ☑" in s and "kunal ☑" in s


class _Collector:
    def __init__(self, root: Path, *, agent: bool, plan_digest: PlanDigest) -> None:
        self.root = root
        self.agent = agent
        self.plan_digest = plan_digest
        self.problems: list[Problem] = []
        self.prereg_bytes: bytes | None = None  # the exact bytes hashed in prereg_text(), written by freeze()

    def problem(self, name: str, reason: str) -> None:
        self.problems.append(Problem(name, reason))

    def read(self, rel: str) -> bytes | None:
        p = self.root / rel
        return p.read_bytes() if p.is_file() else None

    # (config) -------------------------------------------------------------------------------------------------
    def inputs(self) -> dict[str, Any]:
        raw = self.read(INPUTS_FILE)
        if raw is None:
            self.problem("inputs", f"{INPUTS_FILE} is missing")
            return {}
        try:
            cfg = tomllib.loads(raw.decode())
        except tomllib.TOMLDecodeError as exc:
            self.problem("inputs", f"{INPUTS_FILE} does not parse: {exc}")
            return {}
        if cfg.get("schema") != "sl-prereg-freeze-inputs/1":
            self.problem("inputs", f"{INPUTS_FILE} schema must be sl-prereg-freeze-inputs/1")
        return cfg

    # (a) -------------------------------------------------------------------------------------------------------
    def prereg_text(self) -> dict[str, Any]:
        raw = self.read(PREREG)
        if raw is None:
            self.problem("prereg_text", f"{PREREG} is missing")
            return {}
        self.prereg_bytes = raw
        text = raw.decode()
        first = text.splitlines()[0] if text else ""
        if "DRAFT" in first:
            self.problem("prereg_text", "the title still says DRAFT")
        bad = _unfinished_lines(text)
        if bad:
            self.problem("prereg_text", f"PROPOSED/PLANNED/TODO markers remain at {_summarise(bad)}")
        return {"path": PREREG, "sha256": sha256_ref(raw)}

    # (b) -------------------------------------------------------------------------------------------------------
    def prompt_bundle(self) -> dict[str, Any]:
        prompts = self.root / PROMPTS
        if not prompts.is_dir():
            self.problem("prompt_bundle", f"{PROMPTS} is missing (KG-09)")
            return {}
        digest = prompt_bundle_hash(prompts)
        statuses = {
            rel: _front_matter_status((prompts / rel).read_text(encoding="utf-8"))
            for rel in _prompt_paths(prompts)
            if rel.endswith(".md")
        }
        unfrozen = sorted(rel for rel, st in statuses.items() if st != "FROZEN")
        if unfrozen:
            self.problem(
                "prompt_bundle", f"not FROZEN: {', '.join(unfrozen[:6])}" + (" …" if len(unfrozen) > 6 else "")
            )
        marker = prompts / PROMPTS_FROZEN_FILE
        if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != digest:
            self.problem("prompt_bundle", f"{PROMPTS_FROZEN_FILE} is missing or doesn't hold {digest}")
        return {"sha256": digest}

    # (c) -------------------------------------------------------------------------------------------------------
    def model_profiles(self, wanted: list[str]) -> dict[str, str]:
        raw = self.read(PROFILES)
        if raw is None:
            self.problem("model_profiles", f"{PROFILES} is missing (KG-10 #122)")
            return {}
        profiles = tomllib.loads(raw.decode()).get("profiles", {})
        if not wanted:
            self.problem("model_profiles", f"{INPUTS_FILE} names no confirmatory profiles")
        out: dict[str, str] = {}
        for name in wanted:
            prof = profiles.get(name)
            if prof is None:
                self.problem("model_profiles", f"profile {name} is not in {PROFILES}")
                continue
            if prof.get("status") != "FROZEN":
                self.problem("model_profiles", f"profile {name} status is {prof.get('status')!r}, not FROZEN (ADR-023)")
            if not prof.get("model"):
                self.problem("model_profiles", f"profile {name} has no model id")
            empty = [k for k in IDENTITY_KEYS if k in prof and not prof[k]]
            if empty:
                self.problem("model_profiles", f"profile {name} leaves {', '.join(empty)} unpinned")
            out[name] = sha256_ref(canonical(prof))
        return out

    # (d) -------------------------------------------------------------------------------------------------------
    def factory(self) -> dict[str, Any]:
        doc: dict[str, Any] = {}
        raw = self.read(FACTORY_VERSION)
        m = re.search(r'GENERATOR_VERSION\s*=\s*"([^"]+)"', raw.decode()) if raw else None
        if m is None:
            self.problem("factory", f"no GENERATOR_VERSION in {FACTORY_VERSION}")
        else:
            doc["generator_version"] = m.group(1)
        plans: dict[str, str] = {}
        for split in ("eval", "blind"):
            digest = self.plan_digest(split)
            if digest is None:
                self.problem("factory", f"no stratified {split} plan yet (KG-04 splits.plan, #57)")
            else:
                plans[split] = digest
        doc["scenario_plans"] = plans
        manifests: dict[str, str] = {}
        for split, rel in SEALED_MANIFESTS.items():
            if self.agent:  # F7: an agent session never opens sealed splits, not even their MANIFEST
                self.problem("factory", f"{split} MANIFEST not read in an AI-agent session (F7); the operator freezes")
                continue
            data = self.read(rel)
            if data is None:
                self.problem("factory", f"{rel} is missing (run `make factory-all` first)")
            else:
                manifests[split] = sha256_ref(data)
        doc["manifests"] = manifests
        return doc

    # (e) -------------------------------------------------------------------------------------------------------
    def attack_packs(self) -> dict[str, Any]:
        data = self.read(ATTACK_HASHES)  # the only file Claude may read under data/attacks/eval/
        if data is None:
            self.problem("attack_packs_eval", f"{ATTACK_HASHES} is missing (OM-16 #111)")
            return {}
        return {"hashes_txt_sha256": sha256_ref(data)}

    # (f) -------------------------------------------------------------------------------------------------------
    def policy(self) -> dict[str, Any]:
        doc: dict[str, Any] = {}
        meta = self.read(POLICY_META)
        bundle = json.loads(meta).get("bundle_hash") if meta else None
        if not isinstance(bundle, str) or not SHA_REF.match(bundle):
            self.problem("policy", f"no bundle_hash in {POLICY_META} (OM-10; run scripts/opa_bundle.py)")
        else:
            doc["bundle_sha256"] = bundle
        version = self.read(CONTRACTS_VERSION)
        if version is None:
            self.problem("policy", f"{CONTRACTS_VERSION} is missing")
        else:
            doc["contracts_version"] = version.decode().strip()
        return doc

    # (g) -------------------------------------------------------------------------------------------------------
    def analysis(self, cfg: dict[str, Any]) -> dict[str, Any]:
        doc: dict[str, Any] = {}
        stats = self.root / STATS_DIR
        if not stats.is_dir() or not any(stats.rglob("*.py")):
            self.problem("analysis", f"{STATS_DIR} doesn't exist yet (KG-19)")
        else:
            doc["stats_sha256"] = tree_content_hash(stats)
            try:
                dirty = _git(self.root, "status", "--porcelain", "--", STATS_DIR)
            except RuntimeError as exc:
                self.problem("analysis", f"git: {exc}")
            else:
                if dirty:
                    self.problem("analysis", f"{STATS_DIR} has uncommitted changes")
        lock = self.read(UV_LOCK)
        if lock is None:
            self.problem("analysis", f"{UV_LOCK} is missing")
        else:
            doc["uv_lock_sha256"] = sha256_ref(lock)
        glmm = cfg.get("glmm_container_digest")
        if not isinstance(glmm, str) or not SHA_REF.match(glmm):
            self.problem("analysis", f"glmm_container_digest is {glmm!r}, not a sha256 (KG-19 Q1: pinned R container)")
        else:
            doc["glmm_container_digest"] = glmm
        return doc

    # (h) -------------------------------------------------------------------------------------------------------
    def campaign_templates(self, cfg: dict[str, Any]) -> dict[str, str]:
        folder = cfg.get("campaign_templates_dir", "experiments/campaigns")
        names = cfg.get("campaigns") or []
        if not names:
            self.problem("campaign_templates", f"{INPUTS_FILE} names no confirmatory campaigns")
        out: dict[str, str] = {}
        for name in names:
            hits = [
                f"{folder}/{name}{ext}"
                for ext in (".yaml", ".yml", ".json")
                if (self.root / folder / f"{name}{ext}").is_file()
            ]
            if len(hits) != 1:
                self.problem(
                    "campaign_templates",
                    f"need exactly one template for {name} in {folder} (KG-15 E2), found {len(hits)}",
                )
                continue
            data = self.read(hits[0]) or b""
            bad = _unfinished_lines(data.decode())
            if bad:
                self.problem("campaign_templates", f"{hits[0]} has PROPOSED/PLANNED/TODO at {_summarise(bad)}")
            out[name] = sha256_ref(data)
        return out

    # (i) -------------------------------------------------------------------------------------------------------
    def bootstrap(self, cfg: dict[str, Any]) -> dict[str, Any]:
        seed, resamples = cfg.get("bootstrap_seed"), cfg.get("bootstrap_resamples")
        doc: dict[str, Any] = {}
        if not isinstance(seed, int) or isinstance(seed, bool):
            self.problem("bootstrap", f"bootstrap_seed is {seed!r}, not an integer")
        else:
            doc["seed"] = seed
        if not isinstance(resamples, int) or isinstance(resamples, bool) or resamples < MIN_RESAMPLES:
            self.problem("bootstrap", f"bootstrap_resamples is {resamples!r}, need an integer ≥ {MIN_RESAMPLES}")
        else:
            doc["resamples"] = resamples
        return doc

    # sign-offs (Q2: decision (j), Addendum D) -------------------------------------------------------------------
    def signoffs(self, cfg: dict[str, Any]) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for item in cfg.get("required_signoffs") or []:
            path, heading = item.get("path", ""), item.get("heading", "")
            raw = self.read(path)
            section = _section(raw.decode(), heading) if raw else None
            if section is None:
                self.problem("signoffs", f"{heading!r} not found in {path}")
                continue
            missing = [m for m in item.get("require", ["om ☑", "kunal ☑"]) if m.lower() not in section.lower()]
            if missing:
                self.problem("signoffs", f"{heading!r} in {path} lacks {' and '.join(missing)}")
            if UNFINISHED.search(section):
                self.problem("signoffs", f"{heading!r} in {path} is still PROPOSED/PLANNED")
            out.append({"path": path, "heading": heading, "sha256": sha256_ref(section.encode())})
        return out


def collect(
    root: Path = REPO,
    *,
    agent: bool | None = None,
    plan_digest: PlanDigest = default_plan_digest,
) -> tuple[dict[str, Any], list[Problem]]:
    """Every F2 input, hashed, plus every reason it isn't final. Reads nothing under sealed paths when `agent`."""
    inputs, c = _collect(root, agent=agent, plan_digest=plan_digest)
    return inputs, c.problems


def _collect(root: Path, *, agent: bool | None, plan_digest: PlanDigest) -> tuple[dict[str, Any], _Collector]:
    c = _Collector(root, agent=bool(agent_session()) if agent is None else agent, plan_digest=plan_digest)
    cfg = c.inputs()
    inputs = {
        "prereg_text": c.prereg_text(),
        "prompt_bundle": c.prompt_bundle(),
        "model_profiles": c.model_profiles(list(cfg.get("profiles") or [])),
        "factory": c.factory(),
        "attack_packs_eval": c.attack_packs(),
        "policy": c.policy(),
        "analysis": c.analysis(cfg),
        "campaign_templates": c.campaign_templates(cfg),
        "bootstrap": c.bootstrap(cfg),
        "signoffs": c.signoffs(cfg),
    }
    return inputs, c


# ---- frozen dirs ---------------------------------------------------------------------------------------------


def latest(root: Path = REPO) -> str | None:
    p = root / FROZEN / "LATEST"
    return p.read_text(encoding="utf-8").strip() if p.is_file() else None


def sha256sums(folder: Path) -> str:
    names = sorted(p.name for p in folder.iterdir() if p.is_file() and p.name != "SHA256SUMS")
    return "".join(f"{hashlib.sha256((folder / n).read_bytes()).hexdigest()}  {n}\n" for n in names)


def frozen_dirs(root: Path) -> list[str]:
    base = root / FROZEN
    return sorted(p.name for p in base.iterdir() if p.is_dir() and DATE_RE.match(p.name)) if base.is_dir() else []


def used_amendments(root: Path) -> set[str]:
    out: set[str] = set()
    for name in frozen_dirs(root):
        f = root / FROZEN / name / "FREEZE.json"
        if f.is_file():
            amend = json.loads(f.read_text(encoding="utf-8")).get("amendment")
            if amend:
                out.add(amend)
    return out


def _amendment_ok(root: Path, amendment: str) -> str | None:
    raw = (root / AMENDMENTS).read_bytes() if (root / AMENDMENTS).is_file() else None
    section = _section(raw.decode(), f"{amendment} ") if raw else None
    if section is None:
        return f"{amendment} has no entry in {AMENDMENTS} (/amend first)"
    if not _signed_by_both(section):
        return f"{amendment} in {AMENDMENTS} lacks om ☑ and kunal ☑"
    if "Type: AMENDMENT" not in section:
        return f"{amendment} is not Type: AMENDMENT; only an AMENDMENT changes a frozen design (F8)"
    return None


def freeze(
    root: Path = REPO,
    *,
    on: str,
    amendment: str | None = None,
    env: Mapping[str, str] | None = None,
    stdin: IO[str] | None = None,
    ask: Callable[[str], str] = input,
    plan_digest: PlanDigest = default_plan_digest,
) -> Path:
    """F4/F8: write `frozen/<on>/` and move LATEST, or raise FreezeRefused. Never overwrites a frozen dir."""
    markers = agent_session(env)
    if markers:
        raise FreezeRefused(
            f"refusing to freeze: AI-agent session detected ({', '.join(markers)}). "
            "Kunal freezes in his own terminal; Claude may only run --dry-run (F7)."
        )
    s = sys.stdin if stdin is None else stdin
    if not s.isatty():
        raise FreezeRefused("the freeze needs an interactive terminal (operator confirmation)")
    if not DATE_RE.match(on):
        raise FreezeRefused(f"DATE must be YYYY-MM-DD, got {on!r}")
    try:
        Date.fromisoformat(on)
    except ValueError as exc:
        raise FreezeRefused(f"DATE {on!r} is not a calendar date ({exc})") from exc
    if ask(f"Freeze the preregistration as {FROZEN}/{on}? Type the date to confirm: ").strip() != on:
        raise FreezeRefused("confirmation did not match the date")
    inputs, collector = _collect(root, agent=False, plan_digest=plan_digest)
    problems = collector.problems
    if problems:
        raise FreezeRefused(f"refusing to freeze: {len(problems)} input(s) not final", problems)
    prereg = collector.prereg_bytes  # write exactly the bytes that were hashed, never a re-read
    if prereg is None or sha256_ref(prereg) != inputs["prereg_text"].get("sha256"):
        raise FreezeRefused("internal: the prereg bytes do not match their recorded hash")
    frozen = root / FROZEN
    target = frozen / on
    if target.exists():
        raise FreezeRefused(f"{target.relative_to(root)} already exists; frozen dirs are never rewritten")
    parent = latest(root)
    parent_ref: dict[str, str] | None = None
    if parent is not None:
        if amendment is None:
            raise FreezeRefused(f"a freeze already exists ({parent}); a new one needs --amendment AMENDMENT-N (F8)")
        if on <= parent:
            raise FreezeRefused(f"LATEST only moves forward: {on} is not after {parent}")
        if amendment in used_amendments(root):
            raise FreezeRefused(f"{amendment} was already used by an earlier freeze; amendment ids are single-use")
        bad = _amendment_ok(root, amendment)
        if bad:
            raise FreezeRefused(bad)
        parent_doc = (frozen / parent / "FREEZE.json").read_bytes()
        parent_ref = {"date": parent, "freeze_sha256": sha256_ref(parent_doc)}
    elif amendment is not None:
        raise FreezeRefused("the first freeze is not an amendment; drop --amendment")
    doc = {
        "freeze_version": FREEZE_VERSION,
        "date": on,
        "parent": parent_ref,
        "amendment": amendment,
        "inputs": inputs,
    }
    # Write into a temp dir and rename it into place, so a crash never leaves a half-written frozen dir that would
    # block every later freeze (`target.exists()` above).
    frozen.mkdir(parents=True, exist_ok=True)
    tmp = frozen / f".tmp-{on}-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    try:
        (tmp / "preregistration.md").write_bytes(prereg)
        (tmp / "FREEZE.json").write_text(
            json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False, default=_json_default) + "\n",
            encoding="utf-8",
        )
        (tmp / "SHA256SUMS").write_text(sha256sums(tmp), encoding="utf-8")
        os.rename(tmp, target)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    (frozen / "LATEST").write_text(on + "\n", encoding="utf-8")
    return target


# ---- enforcement (F6a/b) -------------------------------------------------------------------------------------

# Inputs a held-out campaign must match live at start. Sealed MANIFEST hashes are excluded: the runner checks the
# loaded bundles' state hashes itself (KG-15 E5), and an agent session must not open them.
LIVE_KEYS: tuple[tuple[str, ...], ...] = (
    ("prereg_text", "sha256"),
    ("analysis", "stats_sha256"),
    ("prompt_bundle", "sha256"),
    ("model_profiles",),
    ("factory", "generator_version"),
    ("factory", "scenario_plans"),
    ("policy", "bundle_sha256"),
    ("policy", "contracts_version"),
    ("campaign_templates",),
    ("attack_packs_eval", "hashes_txt_sha256"),
)


def load_freeze(root: Path = REPO, on: str | None = None) -> dict[str, Any]:
    when = on or latest(root)
    if when is None:
        raise FreezeRefused(f"no frozen preregistration under {FROZEN} (KG-16 freeze not run yet)")
    folder = root / FROZEN / when
    sums = (folder / "SHA256SUMS").read_text(encoding="utf-8") if (folder / "SHA256SUMS").is_file() else None
    if sums != sha256sums(folder):
        raise FreezeRefused(f"{folder.relative_to(root)} does not match its SHA256SUMS (frozen files changed)")
    doc: dict[str, Any] = json.loads((folder / "FREEZE.json").read_text(encoding="utf-8"))
    return doc


def _dig(doc: Any, path: tuple[str, ...]) -> Any:
    for key in path:
        doc = doc.get(key) if isinstance(doc, dict) else None
    return doc


def verify_live(
    root: Path = REPO,
    *,
    on: str | None = None,
    plan_digest: PlanDigest = default_plan_digest,
) -> list[str]:
    """Every pinned input that differs between the frozen FREEZE.json and the working tree (empty = match).
    Safe in an agent session: never opens sealed splits."""
    frozen = load_freeze(root, on)["inputs"]
    live, _ = collect(root, agent=True, plan_digest=plan_digest)
    return [
        f"{'.'.join(path)}: frozen {_dig(frozen, path)!r}, live {_dig(live, path)!r}"
        for path in LIVE_KEYS
        if _dig(frozen, path) != _dig(live, path)
    ]


def expected_prompt_hash(root: Path = REPO, on: str | None = None) -> str:
    """F6b: the prompt bundle hash the KG-09 freeze gate must see for eval/blind runs."""
    value = _dig(load_freeze(root, on)["inputs"], ("prompt_bundle", "sha256"))
    if not isinstance(value, str):
        raise FreezeRefused("the frozen FREEZE.json pins no prompt_bundle.sha256")
    return value
