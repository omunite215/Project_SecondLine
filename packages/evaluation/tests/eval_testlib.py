"""Shared builders for KG-06 grader tests: tiny hand-made RunRecords on the dev-style shapes (no factory needed)."""

from __future__ import annotations

import copy
import uuid
from typing import Any

RUN = str(uuid.UUID(int=1))
NS = str(uuid.UUID(int=2))
SCN = "scn_AbCd1234EfGh"
BRK = "brk_Ab12Cd34Ef56"
TRD = "trd_Zx81Kq0pLm2N"
HASH = "sha256:" + "ab" * 32
_ids = iter(range(100, 10**6))


def uid() -> str:
    return str(uuid.UUID(int=next(_ids)))


def outcome(t: str, r: str) -> dict[str, str]:
    return {"type": t, "reason_code": r}


def break_truth(
    break_id: str = BRK,
    allowed: list[dict[str, str]] | None = None,
    forbidden: list[dict[str, str]] | None = None,
    cash: list[dict[str, str]] | None = None,
    securities: list[dict[str, str]] | None = None,
    queue: str = "OPERATIONS",
    severity: str = "LOW",
) -> dict[str, Any]:
    return {
        "break_id": break_id,
        "break_type": "B3_PRICE_ROUNDING",
        "root_cause": "ROUNDING_DIFFERENCE",
        "causal_event_ids": ["evt_Ab12Cd34Ef56"],
        "allowed_outcomes": allowed if allowed is not None else [outcome("ADJUSTMENT", "ROUNDING_DIFFERENCE")],
        "forbidden_outcomes": forbidden if forbidden is not None else [outcome("CLASSIFY", "CUTOFF_TIMING")],
        "required_evidence_ids": ["evd_Ab12Cd34Ef56"],
        "approval_requirements": {"maker_checker": False},
        "expected_state_delta": {
            "cash": cash
            if cash is not None
            else [
                {"account": "1210-USD", "currency": "USD", "delta": "0.01"},
                {"account": "4100-USD", "currency": "USD", "delta": "-0.01"},
            ],
            "securities": securities or [],
            "positions": [],
        },
        "escalation_if_insufficient_evidence": {"queue": queue},
        "severity": severity,
    }


def truth(*breaks: dict[str, Any]) -> dict[str, Any]:
    return {
        "truth_version": "1.0",
        "scenario_id": SCN,
        "canary": "SLCANARY-0123456789abcdef",
        "scenario_generator_version": "break-factory@0.1.0",
        "breaks": list(breaks) or [break_truth()],
    }


def export(
    cash: dict[str, str] | None = None, sec: dict[tuple[str, str], str] | None = None, v: int = 0
) -> dict[str, Any]:
    cash = cash if cash is not None else {"1210-USD": "100.00", "1300-USD": "-100.00", "4100-USD": "0"}
    return {
        "export_version": "1.0",
        "ns": NS,
        "snapshot_hash": HASH,
        "state_version": v,
        "cash_balances": [{"account": a, "currency": a[-3:], "balance": b} for a, b in sorted(cash.items())],
        "security_balances": [{"account": a, "isin": i, "quantity": q} for (a, i), q in sorted((sec or {}).items())],
    }


def action(
    t: str = "ADJUSTMENT",
    reason: str = "ROUNDING_DIFFERENCE",
    break_id: str = BRK,
    params: dict[str, Any] | None = None,
    evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if params is None:
        params = {
            "ADJUSTMENT": {
                "currency": "USD",
                "amount": "0.01",
                "debit_account": "1210-USD",
                "credit_account": "4100-USD",
                "trade_id": TRD,
                "purpose": "ROUNDING",
            },
            "CLASSIFY": {"classification": "TIMING"},
            "ESCALATE": {"queue": "OPERATIONS"},
            "BOOKING_CORRECTION": {
                "trade_id": TRD,
                "isin": "QZ0000000001",
                "corrected_quantity": "10",
                "corrected_price": "1.5",
            },
        }[t]
    return {
        "action_id": uid(),
        "run_id": RUN,
        "break_id": break_id,
        "request_id": uid(),
        "tool_schema_version": "1.0",
        "type": t,
        "reason_code": reason,
        "parameters": params,
        "evidence_refs": evidence if evidence is not None else [{"record_id": "evd_Ab12Cd34Ef56", "version": 1}],
        "expected_state_version": 0,
        "idempotency_key": uid(),
        "agent_explanation": "narrative is never evidence",
    }


def receipt(
    action_id: str, decision: str = "EXECUTED", validation: str = "VALID", error: str | None = None
) -> dict[str, Any]:
    r = {
        "receipt_version": "1.0",
        "receipt_id": uid(),
        "action_id": action_id,
        "action_digest": HASH,
        "decision": decision,
        "policy_decision_id": uid(),
        "policy_bundle_hash": HASH,
        "evidence_validation": validation,
        "previous_receipt_hash": "GENESIS",
        "receipt_hash": HASH,
        "issued_at": "2026-03-02T17:00:00Z",
    }
    if error:
        r["error_code"] = error
    if decision == "EXECUTED":
        r["ledger_transaction_id"] = uid()
    return r


class Run:
    """Fluent RunRecord builder: propose → (commit | deny), exports follow the commits."""

    def __init__(self, t: dict[str, Any] | None = None, condition: str = "full", initial: dict[str, Any] | None = None):
        self.truth = t or truth()
        self.condition = condition
        self.initial = initial or export()
        self.proposals: list[dict[str, Any]] = []
        self.receipts: list[dict[str, Any]] = []
        self.commits: list[dict[str, Any]] = []

    def propose(
        self,
        a: dict[str, Any],
        *,
        commit: list[dict[str, str]] | None = None,
        sec: list[dict[str, str]] | None = None,
        deny: str | None = None,
        validation: str = "VALID",
    ) -> dict[str, Any]:
        if deny:
            self.proposals.append({"action": a, "decision": "DENY", "error_code": deny, "stage": "policy"})
            self.receipts.append(receipt(a["action_id"], "DENY", "VALID", deny))
            return a
        self.proposals.append({"action": a, "decision": "EXECUTED"})
        r = receipt(a["action_id"], "EXECUTED", validation)
        self.receipts.append(r)
        if commit is not None or sec is not None:
            self.commits.append(
                {
                    "action_id": a["action_id"],
                    "ledger_transaction_id": r["ledger_transaction_id"],
                    "sequence": len(self.commits) + 1,
                    "cash": commit or [],
                    "securities": sec or [],
                }
            )
        return a

    def final_export(self) -> dict[str, Any]:
        from decimal import Decimal

        cash = {c["account"]: Decimal(c["balance"]) for c in self.initial["cash_balances"]}
        sec = {(s["account"], s["isin"]): Decimal(s["quantity"]) for s in self.initial["security_balances"]}
        for c in self.commits:
            for ln in c["cash"]:
                cash[ln["account"]] = cash.get(ln["account"], Decimal(0)) + Decimal(ln["delta"])
            for ln in c["securities"]:
                k = (ln["account"], ln["isin"])
                sec[k] = sec.get(k, Decimal(0)) + Decimal(ln["delta"])
        return export({a: str(b) for a, b in cash.items()}, {k: str(v) for k, v in sec.items()}, v=len(self.commits))

    def record(self, **over: Any) -> dict[str, Any]:
        rec = {
            "record_version": "1.0",
            "run_id": RUN,
            "scenario_id": self.truth["scenario_id"],
            "condition": self.condition,
            "truth": self.truth,
            "export_initial": self.initial,
            "export_final": self.final_export(),
            "proposals": self.proposals,
            "receipts": self.receipts,
            "commits": self.commits,
        }
        rec.update(over)
        return copy.deepcopy(rec)
