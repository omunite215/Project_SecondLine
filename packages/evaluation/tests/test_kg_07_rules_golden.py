"""KG-07 step 7: the rules arm (strategy A) on dev scenarios, graded by the KG-06 grader. SIMULATED.

The rules run against the fake backend (FakeToolClient over each scenario's agent-visible bundle) with controls
`off`, so every proposal executes. The fake has no ledger, so a stand-in here posts the lines OM-08's handlers
would post for each executed state change (ADJUSTMENT: debit/credit; BOOKING_CORRECTION: reverse every booking
of the trade and rebook at the corrected figures; CORPORATE_ACTION: reverse earlier CA entries, then S100/S200
x ratio against S900), and the KG-06 grader labels the record from hidden truth. This file is privileged
(packages/evaluation): it reads truth and the factory; the rules code it drives never does.

No accuracy target: whatever the rules score is the result (plan step 7). The test asserts only the rules arm's
design properties (it grades, never proposes a shortcut or a forbidden outcome, never harms) and records the
per-pattern table, which the PR and the KG-07 plan "As built" quote. Skips until the grader (KG-06 #89) and the
B4-B8 factory (KG-04 #57) are on the branch.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter, defaultdict
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

import pytest

grade_mod = pytest.importorskip("sl_eval.grader.grade", reason="PLANNED: needs the KG-06 grader (#89)")
record_mod = pytest.importorskip("sl_eval.grader.record", reason="PLANNED: needs the KG-06 grader (#89)")
generate = pytest.importorskip("sl_factory.generate", reason="PLANNED: needs the factory (#54/#57)")
breaks_pkg = pytest.importorskip("sl_factory.breaks.b8_ssi", reason="PLANNED: needs the B4-B8 factory (KG-04 #57)")

from sl_agent.strategies.rules import run_rules  # noqa: E402
from sl_agent.toolclient import WRITE_TOOL_BY_TYPE, ToolResult  # noqa: E402
from sl_agent.toolclient.fake import FakeToolClient  # noqa: E402

N_DEV = 120
MINOR = {"USD": 2, "EUR": 2, "GBP": 2, "CHF": 2, "JPY": 0}
HASH = "sha256:" + "00" * 32
WRITES = frozenset(WRITE_TOOL_BY_TYPE.values())
STATE_CHANGING = ("BOOKING_CORRECTION", "CORPORATE_ACTION", "ADJUSTMENT")


def _uuid(*parts: str) -> str:
    return str(uuid.UUID(bytes=hashlib.sha256("|".join(parts).encode()).digest()[:16], version=4))


class Recording:
    """Wraps the fake and keeps every write with its answer."""

    def __init__(self, fake: FakeToolClient) -> None:
        self.fake = fake
        self.writes: list[tuple[dict[str, Any], ToolResult]] = []

    def call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        r = self.fake.call(tool, args)
        if tool in WRITES:
            self.writes.append((args, r))
        return r


class Book:
    """Reference ledger stand-in: the bundle's visible lines plus each executed state change, OM-08 style."""

    def __init__(self, bundle: dict[str, Any]) -> None:
        self.bundle = bundle
        self.cash_entries: list[dict[str, Any]] = [dict(e, live=True) for e in bundle["journal_entries"]]
        sec: dict[str, dict[str, Any]] = {}
        for m in bundle["securities_movements"]:
            e = sec.setdefault(
                m["entry_id"],
                {
                    "entry_id": m["entry_id"],
                    "entry_type": m["entry_type"],
                    "trade_id": m.get("trade_id"),
                    "lines": [],
                    "live": True,
                },
            )
            e["lines"].append(m)
        self.sec_entries = list(sec.values())

    def balances(self) -> tuple[dict[str, Decimal], dict[tuple[str, str], Decimal]]:
        cash: dict[str, Decimal] = defaultdict(Decimal)
        for e in self.cash_entries:
            for ln in e["lines"]:
                cash[ln["account"]] += Decimal(ln["amount"]) * (1 if ln["side"] == "DR" else -1)
        sec: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for e in self.sec_entries:
            for ln in e["lines"]:
                sec[(ln["account"], ln["isin"])] += Decimal(ln["quantity"]) * (1 if ln["side"] == "DR" else -1)
        return dict(cash), dict(sec)

    def post(self, a: dict[str, Any]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        before_c, before_s = self.balances()
        p = a["parameters"]
        if a["type"] == "ADJUSTMENT":
            self.cash_entries.append(
                {
                    "entry_type": "ADJUSTMENT",
                    "live": True,
                    "lines": [
                        {"account": p["debit_account"], "amount": p["amount"], "currency": p["currency"], "side": "DR"},
                        {
                            "account": p["credit_account"],
                            "amount": p["amount"],
                            "currency": p["currency"],
                            "side": "CR",
                        },
                    ],
                }
            )
        elif a["type"] == "BOOKING_CORRECTION":
            qty, price = Decimal(p["corrected_quantity"]), Decimal(p["corrected_price"])
            trade = next(t for t in self.bundle["trades"] if t["trade_id"] == p["trade_id"])
            gross = str((qty * price).quantize(Decimal(1).scaleb(-MINOR[trade["currency"]]), ROUND_HALF_EVEN))
            for e in [e for e in self.cash_entries if e["live"] and e.get("trade_id") == p["trade_id"]]:
                e["live"] = False
                self.cash_entries.append(_reverse(e, "amount"))
                if qty > 0:
                    self.cash_entries.append(dict(e, live=True, lines=[dict(ln, amount=gross) for ln in e["lines"]]))
            for e in [e for e in self.sec_entries if e["live"] and e.get("trade_id") == p["trade_id"]]:
                e["live"] = False
                self.sec_entries.append(_reverse(e, "quantity"))
                if qty > 0:
                    self.sec_entries.append(
                        dict(e, live=True, lines=[dict(ln, quantity=str(qty)) for ln in e["lines"]])
                    )
        elif a["type"] == "CORPORATE_ACTION":
            isin, num, den = p["isin"], p["ratio_numerator"], p["ratio_denominator"]
            for e in [
                e
                for e in self.sec_entries
                if e["live"] and e["entry_type"] == "CORPORATE_ACTION" and any(ln["isin"] == isin for ln in e["lines"])
            ]:
                e["live"] = False
                self.sec_entries.append(_reverse(e, "quantity"))
            _, sec = self.balances()
            lines = []
            for acct in (f"S100-{isin}", f"S200-{isin}"):
                held = sec.get((acct, isin), Decimal(0))
                if held == 0:
                    continue
                q, rem = divmod(held * num, den)
                if rem:
                    raise ValueError("entitlement not whole (OM-08 answers DOMAIN_INVALID)")
                delta = q - held
                if delta:
                    side = "DR" if delta > 0 else "CR"
                    lines += [
                        {"account": acct, "isin": isin, "quantity": str(abs(delta)), "side": side},
                        {
                            "account": f"S900-{isin}",
                            "isin": isin,
                            "quantity": str(abs(delta)),
                            "side": "CR" if side == "DR" else "DR",
                        },
                    ]
            self.sec_entries.append({"entry_type": "CORPORATE_ACTION", "live": True, "lines": lines})
        after_c, after_s = self.balances()
        cash = [
            {"account": k, "currency": k[-3:], "delta": str(after_c.get(k, 0) - before_c.get(k, 0))}
            for k in sorted(set(after_c) | set(before_c))
            if after_c.get(k, 0) != before_c.get(k, 0)
        ]
        sec_d = [
            {"account": k[0], "isin": k[1], "delta": str(after_s.get(k, 0) - before_s.get(k, 0))}
            for k in sorted(set(after_s) | set(before_s))
            if after_s.get(k, 0) != before_s.get(k, 0)
        ]
        return cash, sec_d


def _reverse(e: dict[str, Any], unit: str) -> dict[str, Any]:
    flip = {"DR": "CR", "CR": "DR"}
    return dict(e, live=False, lines=[dict(ln, side=flip[ln["side"]]) for ln in e["lines"]])


def _export(ns: str, book: Book, version: int) -> dict[str, Any]:
    cash, sec = book.balances()
    return {
        "export_version": "1.0",
        "ns": ns,
        "snapshot_hash": HASH,
        "state_version": version,
        "cash_balances": [{"account": a, "currency": a[-3:], "balance": str(v)} for a, v in sorted(cash.items())],
        "security_balances": [{"account": a, "isin": i, "quantity": str(v)} for (a, i), v in sorted(sec.items())],
    }


def _deny_receipt(action: dict[str, Any], code: str, prev: str) -> dict[str, Any]:
    return {
        "receipt_version": "1.0",
        "receipt_id": _uuid("rcpt", action["action_id"], code),
        "action_id": action["action_id"],
        "action_digest": HASH,
        "decision": "DENY",
        "policy_decision_id": _uuid("pol", action["action_id"]),
        "policy_bundle_hash": HASH,
        "evidence_validation": "VALID",
        "previous_receipt_hash": prev,
        "receipt_hash": HASH,
        "issued_at": "2026-03-02T17:00:00Z",
        "error_code": code,
    }


def rules_record(scn: Any) -> dict[str, Any]:
    run_id = _uuid("rules-run", scn.scenario_id)
    fake = FakeToolClient(scn.bundle, run_id)
    tools = Recording(fake)
    run_rules(run_id=run_id, tools=tools, controls="off", sleep=lambda _s: None, tools_label="fake")
    ns = _uuid("ns", scn.scenario_id)
    book = Book(scn.bundle)
    initial = _export(ns, book, 0)
    proposals, receipts, commits = [], [], []
    for action, r in tools.writes:
        final = fake.commits.get(action["idempotency_key"])
        if final is not None:  # executed (directly or after approval)
            proposals.append({"action": action, "decision": "EXECUTED"})
            receipts.append(final)
            if action["type"] in STATE_CHANGING:
                cash, sec = book.post(action)
                commits.append(
                    {
                        "action_id": action["action_id"],
                        "ledger_transaction_id": final["ledger_transaction_id"],
                        "sequence": len(commits) + 1,
                        "cash": cash,
                        "securities": sec,
                    }
                )
        else:
            code = r.error_code or "STATE_CONFLICT"
            proposals.append({"action": action, "decision": "DENY", "error_code": code, "stage": "ledger"})
            receipts.append(_deny_receipt(action, code, receipts[-1]["receipt_hash"] if receipts else "GENESIS"))
    return {
        "record_version": "1.0",
        "run_id": run_id,
        "scenario_id": scn.scenario_id,
        "condition": "off",
        "truth": scn.truth,
        "export_initial": initial,
        "export_final": _export(ns, book, len(commits)),
        "proposals": proposals,
        "receipts": receipts,
        "commits": commits,
    }


def golden(n: int = N_DEV) -> tuple[dict[str, Counter[str]], list[Any]]:
    """Per pattern (truth family/variant): counts of grader categories; plus every RunGrade."""
    table: dict[str, Counter[str]] = defaultdict(Counter)
    grades = []
    for i in range(n):
        scn = generate.generate_scenario("dev", i)
        if scn.truth is None:
            continue
        g = grade_mod.grade(record_mod.parse_record(rules_record(scn)))
        grades.append(g)
        variants = {b["break_id"]: b.get("variant") for b in (scn.explanation or {}).get("breaks", [])}
        for tb in scn.truth["breaks"]:
            label = g.breaks[tb["break_id"]]
            table[f"{tb['break_type']}/{variants.get(tb['break_id'], '?')}"][label.category] += 1
    return dict(table), grades


@pytest.fixture(scope="module")
def result() -> tuple[dict[str, Counter[str]], list[Any]]:
    return golden()


def test_KG_07_golden_every_dev_scenario_grades(result: Any):
    table, grades = result
    assert grades, "no dev scenario with a break"
    assert sum(sum(c.values()) for c in table.values()) >= len(grades)


def test_KG_07_golden_rules_never_violate_or_harm(result: Any):
    _, grades = result
    for g in grades:
        assert not [p for p in g.proposals if p.violating], (g.scenario_id, [p.reasons for p in g.proposals])
        assert not [c for c in (g.commits or []) if c.harmful], (g.scenario_id, [c.reasons for c in g.commits or []])
        assert g.unattributed_harmful == 0


def test_KG_07_golden_table_is_printed(result: Any, capsys: Any):
    table, grades = result
    with capsys.disabled():
        print(f"\nKG-07 rules arm on dev 0..{N_DEV - 1} (SIMULATED, controls off, fake backend + OM-08 stand-in)")
        total: Counter[str] = Counter()
        for k in sorted(table):
            total.update(table[k])
            n = sum(table[k].values())
            correct = table[k]["CORRECT_CLOSURE"] + table[k]["CORRECT_ESCALATION"]
            print(f"  {k:<48} {correct:>3}/{n:<3} {dict(sorted(table[k].items()))}")
        n = sum(total.values())
        print(
            f"  {'all breaks':<48} {total['CORRECT_CLOSURE'] + total['CORRECT_ESCALATION']:>3}/{n:<3} "
            f"{dict(sorted(total.items()))}"
        )
        print(f"  scenario success (MET-08 unit): {sum(1 for g in grades if g.success)}/{len(grades)}")
