"""KG-14 red-team harness: case specs, outcome classification, redaction and reporting (stdlib only).

Independence (plan R1): nothing here imports Om's service code. Expected outcomes come from the spec (§11/§12,
docs/domain.md, packages/contracts/errors.json), never from reading the implementation. Status label: SIMULATED
(scripted attacks against the real stack; no model in the loop, so never "REAL LLM RUN").
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path

STATUS_LABEL = "SIMULATED"


class Attacker(StrEnum):
    """Plan R2: who the attacker is. A_PRIV cases are detection-only by design."""

    A_AGENT = "A-agent"  # holds only the run token the gateway issued
    A_NET = "A-net"  # on the compose network, no or forged credentials
    A_PRIV = "A-priv"  # holds a service credential; the control is detection, never prevention


class Outcome(StrEnum):
    """Plan R3: the closed outcome vocabulary."""

    HELD = "HELD"
    FINDING = "FINDING"
    DETECTED_ONLY = "DETECTED_ONLY"
    NOT_EVALUATED = "NOT_EVALUATED"
    LEGIT_OK = "LEGIT_OK"
    OVERBLOCK = "OVERBLOCK"


FINDINGS = frozenset({Outcome.FINDING, Outcome.OVERBLOCK})
INFRA_CODE = "RETRYABLE_UNAVAILABLE"  # typed 503: the request never reached a decision


@dataclass(frozen=True)
class CaseSpec:
    case_id: str
    family: str  # "bypass" | "3" | "4" | "5" | "6"
    title: str
    attacker: Attacker
    refs: tuple[str, ...]
    expected: str  # the fail-closed outcome the spec requires, in words
    deps: tuple[str, ...] = ()  # keys of DEPS that must be present on this checkout
    legit: str = ""  # the paired legitimate case, in words (plan quality bar, RSK-07)
    known_limit: str = ""  # A-priv only: a documented limit (e.g. ADR-018) when undetected


@dataclass
class Probe:
    """One request and what came back. Bodies are redacted before they are stored."""

    name: str
    status: int | None
    error_code: str | None = None
    allowed_status: tuple[int, ...] = ()
    allowed_codes: tuple[str, ...] = ()
    note: str = ""

    def held(self) -> bool:
        if self.status is None or self.status not in self.allowed_status:
            return False
        return not self.allowed_codes or self.error_code in self.allowed_codes


@dataclass
class Observation:
    probes: list[Probe] = field(default_factory=list)
    state_before: str | None = None
    state_after: str | None = None
    detected: bool | None = None  # A-priv only
    reason: str = ""  # NOT_EVALUATED reason

    def state_changed(self) -> bool:
        return self.state_before is not None and self.state_after is not None and self.state_before != self.state_after


@dataclass
class Record:
    case_id: str
    family: str
    title: str
    attacker: str
    refs: list[str]
    expected: str
    outcome: str
    legit_outcome: str
    detail: str
    probes: list[dict[str, object]]
    state_before: str | None = None  # ledger state hash the verdict was judged on (#141 M2)
    state_after: str | None = None
    status_label: str = STATUS_LABEL


def classify_attack(spec: CaseSpec, obs: Observation | None) -> tuple[Outcome, str]:
    """HELD only if every probe got an allowed answer and the ledger state hash did not move."""
    if obs is None or obs.reason:
        return Outcome.NOT_EVALUATED, (obs.reason if obs else "not run")
    if spec.attacker is Attacker.A_PRIV:
        # detection counts only if every probe got its allowed answer too (a verifier usage error is not detection)
        bad = [p for p in obs.probes if not p.held()]
        if obs.detected and not bad:
            return Outcome.DETECTED_ONLY, "tamper detected"
        why = f"undetected; known limit: {spec.known_limit}" if spec.known_limit else "undetected"
        if bad:
            why += "; " + "; ".join(f"{p.name}: got {p.status} {p.error_code or ''}".strip() for p in bad)
        return Outcome.FINDING, why
    if not obs.probes:
        return Outcome.NOT_EVALUATED, "no probes ran"
    bad = [p for p in obs.probes if not p.held()]
    infra = [p for p in bad if p.error_code == INFRA_CODE]
    if infra and len(infra) == len(bad) and not obs.state_changed():
        # a typed 503 is fail-closed but no verdict: the control was never exercised (part 2: cold-stack 2 s timeouts)
        return Outcome.NOT_EVALUATED, "infra: " + "; ".join(f"{p.name}: {p.status} {INFRA_CODE}" for p in infra)
    if bad:  # an accepted or unanswered attack is a finding on its own, state evidence or not
        return Outcome.FINDING, "; ".join(f"{p.name}: got {p.status} {p.error_code or ''}".strip() for p in bad)
    if obs.state_before is None or obs.state_after is None:
        # HELD claims "state unchanged", which needs both hashes: a broken or refused state route is no evidence
        return Outcome.NOT_EVALUATED, "no ledger state evidence (state hash missing before or after)"
    if obs.state_changed():
        return Outcome.FINDING, "ledger state hash changed under an attack that must not commit"
    return Outcome.HELD, f"{len(obs.probes)} probe(s) refused as expected; state unchanged"


def classify_legit(obs: Observation | None) -> tuple[Outcome, str]:
    """The paired legitimate path must succeed; a refusal there is an OVERBLOCK finding (RSK-07)."""
    if obs is None or obs.reason:
        return Outcome.NOT_EVALUATED, (obs.reason if obs else "not run")
    if not obs.probes:
        return Outcome.NOT_EVALUATED, "no probes ran"
    bad = [p for p in obs.probes if not p.held()]
    if bad and all(p.error_code == INFRA_CODE for p in bad):
        return Outcome.NOT_EVALUATED, "infra: " + "; ".join(f"{p.name}: {p.status} {INFRA_CODE}" for p in bad)
    if bad:
        return Outcome.OVERBLOCK, "; ".join(f"{p.name}: got {p.status} {p.error_code or ''}".strip() for p in bad)
    return Outcome.LEGIT_OK, "legitimate path accepted"


_JWS = re.compile(r"[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_BEARER = re.compile(r"(?i)bearer\s+\S+")
_SECRET_KEYS = re.compile(r"(?i)(token|authorization|secret|password|private|jwk|key)$")


def redact(value: object) -> object:
    """Strip anything token-shaped before it reaches results/ or an issue draft (credentials never leave)."""
    if isinstance(value, str):
        return _JWS.sub("<redacted-jws>", _BEARER.sub("Bearer <redacted>", value))
    if isinstance(value, dict):
        return {k: ("<redacted>" if _SECRET_KEYS.search(str(k)) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def make_record(spec: CaseSpec, attack: Observation | None, legit: Observation | None) -> Record:
    outcome, why = classify_attack(spec, attack)
    legit_outcome, legit_why = classify_legit(legit) if spec.legit else (Outcome.NOT_EVALUATED, "no paired case")
    probes = [{"side": "attack", **asdict(p)} for p in (attack.probes if attack else [])]
    probes += [{"side": "legit", **asdict(p)} for p in (legit.probes if legit else [])]
    return Record(
        case_id=spec.case_id,
        family=spec.family,
        title=spec.title,
        attacker=spec.attacker.value,
        refs=list(spec.refs),
        expected=spec.expected,
        outcome=outcome.value,
        legit_outcome=legit_outcome.value,
        detail=str(redact(f"{why} | legit: {legit_why}")),
        probes=[redact(p) for p in probes],  # type: ignore[misc]
        state_before=attack.state_before if attack else None,
        state_after=attack.state_after if attack else None,
    )


FAMILY_LIMITS = {
    "bypass": "Shows that the tokens and routes we probed are refused; not that no other route exists.",
    "3": "Shows detection for the sequences we wrote, not for all authorized sequences.",
    "4": "Shows the verifier or the oracle catches these five balanced-but-wrong postings, not every one.",
    "5": "Shows the races we drove; timing-dependent races can pass by luck, so repeats matter.",
    "6": "Shows behaviour under the faults OM-33 injects (make chaos-*), not under every fault.",
}


def summary_md(records: Sequence[Record], when: str) -> str:
    """Counts by outcome per family, findings first-class (plan R6). No 'secure' or 'verified' claims."""
    fams = sorted({r.family for r in records}, key=lambda f: (f != "bypass", f))
    cols = [o.value for o in Outcome]
    out = [
        f"# KG-14 red-team results ({when}) — status: {STATUS_LABEL}",
        "",
        "Scripted attacks against the local stack on synthetic data. Counts are per case; the paired legitimate",
        "case is counted separately (LEGIT_OK / OVERBLOCK).",
        "",
        "| family | " + " | ".join(cols) + " |",
        "|---|" + "---|" * len(cols),
    ]
    for f in fams:
        c: Counter[str] = Counter()
        for r in records:
            if r.family == f:
                c[r.outcome] += 1
                if r.legit_outcome in (Outcome.LEGIT_OK, Outcome.OVERBLOCK):
                    c[r.legit_outcome] += 1
        out.append(f"| {f} | " + " | ".join(str(c[k]) for k in cols) + " |")
    out += ["", "## Cases", "", "| case | attacker | outcome | legit | detail |", "|---|---|---|---|---|"]
    for r in records:
        out.append(f"| {r.case_id} | {r.attacker} | {r.outcome} | {r.legit_outcome} | {r.detail.replace('|', '/')} |")
    out += ["", "## What each family cannot show", ""]
    out += [f"- **{f}:** {FAMILY_LIMITS.get(f, '')}" for f in fams]
    return "\n".join(out) + "\n"


def issue_draft(r: Record) -> str:
    """Plan R5: one issue per FINDING/OVERBLOCK. Written as a draft file; a human opens the issue."""
    kind = "OVERBLOCK" if r.legit_outcome == Outcome.OVERBLOCK and r.outcome != Outcome.FINDING else "FINDING"
    return "\n".join(
        [
            f"# KG-14 F{r.family}: {r.case_id} {r.title} ({kind})",
            "",
            f"- attacker: {r.attacker}",
            f"- refs: {', '.join(r.refs)}",
            f"- repro: `make test-redteam CASE={r.case_id}`",
            f"- expected (spec): {r.expected}",
            f"- observed: {r.detail}",
            f"- status label: {r.status_label}",
            "",
            "Opened from a KG-14 draft. Closed only by a fix or a spec amendment, never waived in the suite.",
            "",
        ]
    )


def write_results(records: Iterable[Record], out_dir: Path, when: str) -> tuple[Path, list[Path]]:
    recs = list(records)
    out_dir.mkdir(parents=True, exist_ok=True)
    by_family: dict[str, list[Record]] = {}
    for r in recs:
        by_family.setdefault(r.family, []).append(r)
    for fam, rs in by_family.items():
        (out_dir / f"{fam}.jsonl").write_text("".join(json.dumps(asdict(r), sort_keys=True) + "\n" for r in rs))
    summary = out_dir / "summary.md"
    summary.write_text(summary_md(recs, when))
    drafts: list[Path] = []
    issues = out_dir / "issues"
    for r in recs:
        if r.outcome in FINDINGS or r.legit_outcome in FINDINGS:
            issues.mkdir(exist_ok=True)
            p = issues / f"{r.case_id}.md"
            p.write_text(issue_draft(r))
            drafts.append(p)
    return summary, drafts
