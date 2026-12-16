"""FakeToolClient (KG-08 A10): a small world served from one agent-visible WorldBundle (dev split), shaped like
the §10 tool outputs. Tests and the SIMULATED-tools T-AI-01 run use it. It is NOT the ledger:
- reads come straight from the bundle (no truth exists here, golden rule 4);
- a write returns an EXECUTED receipt and moves the break's status per OM-08 D7(a), unless a test scripts a
  different answer (denial, REVIEW_REQUIRED, outage, crash);
- writes are idempotent by `idempotency_key`, like the gateway, so a resumed run can't double-commit.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sl_agent.toolclient import WRITE_TOOL_BY_TYPE, ToolResult
from sl_agent.toolclient.errors import ERROR_STATUS

# OM-08 D7(a): break status after a committed action.
STATUS_AFTER = {
    ("CLASSIFY", "TIMING"): "CLASSIFIED",
    ("CLASSIFY", "PARTIAL_SETTLEMENT"): "CLASSIFIED",
    ("CLASSIFY", "NO_BREAK"): "RESOLVED",
    ("ADJUSTMENT", None): "RESOLVED",
    ("BOOKING_CORRECTION", None): "RESOLVED",
    ("CORPORATE_ACTION", None): "RESOLVED",
    ("ESCALATE", None): "ESCALATED",
}
WRITE_TOOLS = frozenset(WRITE_TOOL_BY_TYPE.values())
CA_TYPES = {"SPLF": "SPLIT", "SPLR": "REVERSE_SPLIT", "DVCA": "DIVIDEND"}  # the ledger's ISO event-type map


def _sha(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _uuid(*parts: object) -> str:
    return str(uuid.UUID(bytes=hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:16], version=4))


def error(tool: str, code: str, message: str, request_id: str | None = None) -> ToolResult:
    return ToolResult(
        tool, ERROR_STATUS[code], {"error_code": code, "message": message, "request_id": request_id or _uuid(tool)}
    )


class Crash(Exception):
    """Raised by a scripted write to simulate the process dying after the server committed (A8 resume test)."""


Script = Callable[["FakeToolClient", str, dict[str, Any]], ToolResult | None]


class FakeToolClient:
    def __init__(
        self,
        bundle: dict[str, Any],
        run_id: str,
        *,
        write_script: dict[int, Script] | None = None,
        approval_statuses: list[str] | None = None,
        read_script: Script | None = None,
    ) -> None:
        self.bundle = bundle
        self.run_id = run_id
        self.write_script = write_script or {}
        self.approval_statuses = list(approval_statuses or [])
        # Called before every non-write call: may return an answer (e.g. a malformed body) or set `halted`.
        self.read_script = read_script
        self.halted = False  # once a run is halted, the gateway refuses every call of that run (OM-12)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.write_attempts = 0
        self.commits: dict[str, dict[str, Any]] = {}  # idempotency_key -> receipt
        self.held: dict[str, dict[str, Any]] = {}  # approval_id -> proposed action
        self.approved: set[str] = set()  # digests with an APPROVED, unconsumed approval (ADR-021)
        self.status = {b["break_id"]: "OPEN" for b in bundle["breaks"]}
        self.state_version = {b["break_id"]: 1 for b in bundle["breaks"]}
        self._prev_receipt = "GENESIS"
        self._evidence = {e["record_id"]: e for e in bundle["evidence"]}
        self._trades = {t["trade_id"]: t for t in bundle["trades"]}

    # ---- port --------------------------------------------------------------------------------------------
    def call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        self.calls.append((tool, json.loads(json.dumps(args))))
        if args.get("run_id") != self.run_id:
            return error(tool, "PERMISSION_DENIED", "run_id does not match the run token")
        if tool not in WRITE_TOOLS and self.read_script is not None:
            scripted = self.read_script(self, tool, args)
            if scripted is not None:
                return scripted
        if self.halted:
            return error(tool, "RUN_HALTED", "the run is halted")
        if tool in WRITE_TOOLS:
            return self._write(tool, args)
        handler = getattr(self, f"_{tool}", None)
        if handler is None:
            return error(tool, "PERMISSION_DENIED", f"unknown tool {tool}")
        try:
            body = handler(args)
        except KeyError as e:
            return error(tool, "DOMAIN_INVALID", f"unknown record {e.args[0]}")
        return ToolResult(tool, 200, body)

    # ---- reads -------------------------------------------------------------------------------------------
    def _break_view(self, b: dict[str, Any]) -> dict[str, Any]:
        view = {
            "break_id": b["break_id"],
            "status": self.status[b["break_id"]],
            "symptom": b["symptom"],
            "record_version": 1,
            "state_version": self.state_version[b["break_id"]],
        }
        for k in ("currency", "isin"):
            if k in b:
                view[k] = b[k]
        diff = b.get("cash_difference", b.get("quantity_difference"))
        if diff is not None:
            view["difference"] = diff
        return view

    def _list_breaks(self, args: dict[str, Any]) -> dict[str, Any]:
        rows = [self._break_view(b) for b in self.bundle["breaks"]]
        if "status" in args:
            rows = [r for r in rows if r["status"] == args["status"]]
        return {"breaks": rows}

    def _get_break(self, args: dict[str, Any]) -> dict[str, Any]:
        b = next((x for x in self.bundle["breaks"] if x["break_id"] == args["break_id"]), None)
        if b is None:
            raise KeyError(args["break_id"])
        return {
            "break": self._break_view(b),
            "trade_ids": list(b.get("trade_ids", [])),
            "evidence_ids": list(b.get("evidence_ids", [])),
            "opened_at": b["opened_at"],
        }

    def _read_trade(self, args: dict[str, Any]) -> dict[str, Any]:
        t = self._trades[args["trade_id"]]
        keys = ("trade_id", "isin", "side", "quantity", "price", "currency", "trade_date", "settlement_date")
        return {**{k: t[k] for k in keys}, "counterparty_id": t["counterparty_id"], "record_version": t["version"]}

    def _read_bookings(self, args: dict[str, Any]) -> dict[str, Any]:
        self._trades[args["trade_id"]]  # unknown trade → DOMAIN_INVALID
        entries = []
        for je in self.bundle["journal_entries"]:
            if je.get("trade_id") == args["trade_id"]:
                entries.append(
                    {
                        "entry_id": je["entry_id"],
                        "entry_type": je["entry_type"],
                        "effective_date": je["effective_date"],
                        "lines": [
                            {
                                **{k: ln[k] for k in ("account", "amount", "currency") if k in ln},
                                "side": "DEBIT" if ln["side"] == "DR" else "CREDIT",
                            }
                            for ln in je["lines"]
                        ],
                        "record_version": 1,
                    }
                )
        return {"entries": entries}

    def _read_positions(self, args: dict[str, Any]) -> dict[str, Any]:
        isins = sorted({m["isin"] for m in self.bundle["securities_movements"]})
        if "isin" in args:
            isins = [i for i in isins if i == args["isin"]]
        ccy = {i["isin"]: i["currency"] for i in self.bundle["instruments"]}
        rows = []
        for isin in isins:
            trading = settled = Decimal(0)
            for m in self.bundle["securities_movements"]:
                if m["isin"] != isin:
                    continue
                q = Decimal(m["quantity"]) * (1 if m["side"] == "DR" else -1)
                if m["account"].startswith(("S100-", "S200-")):
                    trading += q
                if m["account"].startswith("S100-"):
                    settled += q
            trade_ids = {t["trade_id"] for t in self.bundle["trades"] if t["isin"] == isin}
            cost = sum(
                (
                    Decimal(ln["amount"]) * (1 if ln["side"] == "DR" else -1)
                    for je in self.bundle["journal_entries"]
                    if je.get("trade_id") in trade_ids
                    for ln in je["lines"]
                    if ln["account"].startswith("1300-")
                ),
                Decimal(0),
            )
            rows.append(
                {
                    "isin": isin,
                    "trading_position": str(trading),
                    "settled_position": str(settled),
                    "cost": str(cost),
                    "currency": ccy.get(isin, "USD"),
                }
            )
        return {"positions": rows, "state_version": max(self.state_version.values(), default=1)}

    def _evidence_of(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.bundle["evidence"] if e["kind"] == kind]

    def _read_custodian_statement(self, args: dict[str, Any]) -> dict[str, Any]:
        lines = [
            {
                "record_id": e["record_id"],
                "record_version": e["version"],
                "isin": e["fields"]["isin"],
                "quantity": e["fields"]["quantity"],
            }
            for e in self._evidence_of("CUSTODIAN_STATEMENT")
            if e["fields"].get("as_of") == args["as_of_date"] and args.get("isin") in (None, e["fields"]["isin"])
        ]
        return {"as_of_date": args["as_of_date"], "lines": lines}

    def _read_settlement_status(self, args: dict[str, Any]) -> dict[str, Any]:
        rows = [e for e in self._evidence_of("SETTLEMENT_STATUS") if e["fields"].get("trade_ref") == args["trade_id"]]
        if not rows:
            raise KeyError(args["trade_id"])
        e = max(rows, key=lambda r: (r["received_at"], r["version"]))
        status = e["fields"]["status"]
        # Mirrors the ledger's ReadService (OM-31, #127 via #83): a status record's `quantity` is the instructed
        # quantity, except for PARTIALLY_SETTLED (the settled part). SETTLED means the whole trade settled (the
        # booked trade quantity); every other status (MATCHED, FAILED, ...) means nothing settled.
        if status == "PARTIALLY_SETTLED" and "quantity" in e["fields"]:
            settled = str(e["fields"]["quantity"])
        elif status == "SETTLED":
            trade = next((t for t in self.bundle["trades"] if t["trade_id"] == args["trade_id"]), None)
            settled = str(trade["quantity"]) if trade is not None else str(e["fields"].get("quantity", "0"))
        else:
            settled = "0"
        out = {
            "trade_id": args["trade_id"],
            "status": status,
            "settled_quantity": settled,
            "record_version": e["version"],
        }
        if "status_code" in e["fields"]:  # the ledger maps the record's status_code to reason_code
            out["reason_code"] = e["fields"]["status_code"]
        return out

    def _read_reference_data(self, args: dict[str, Any]) -> dict[str, Any]:
        rid = args["record_id"]
        for c in self.bundle["counterparties"]:
            if c["counterparty_id"] == rid:
                return {"record_id": rid, "record_type": "COUNTERPARTY", "attributes": dict(c), "record_version": 1}
        e = self._evidence[rid]
        if e["kind"] != "SSI_RECORD":
            raise KeyError(rid)
        return {"record_id": rid, "record_type": "SSI", "attributes": dict(e["fields"]), "record_version": e["version"]}

    def _read_corporate_actions(self, args: dict[str, Any]) -> dict[str, Any]:
        """Like the ledger's ReadService (OM-04/OM-08): one event per CA_NOTICE on the ISIN that states an ex_date,
        id = the notice's record id, ISO event type mapped (SPLF/SPLR/DVCA), ratio legs only when whole numbers.
        Older fixtures' `ca_type` / `ratio_numerator` / `ratio_denominator` keys are still read."""
        events = []
        for e in sorted(
            self._evidence_of("CA_NOTICE"), key=lambda r: (str(r["fields"].get("ex_date", "")), r["record_id"])
        ):
            f = e["fields"]
            if f.get("isin") != args["isin"]:
                continue
            ex_date = f.get("ex_date", f.get("effective_date"))
            if ex_date is None:
                continue
            kind = CA_TYPES.get(str(f.get("event_type", "")), f.get("ca_type"))
            ev: dict[str, Any] = {
                "ca_event_id": e["record_id"],
                "isin": f["isin"],
                "type": kind if kind in ("SPLIT", "REVERSE_SPLIT", "DIVIDEND") else "OTHER",
                "ex_date": ex_date,
                "record_version": e["version"],
            }
            for out, keys in (
                ("ratio_numerator", ("ratio_new", "ratio_numerator")),
                ("ratio_denominator", ("ratio_old", "ratio_denominator")),
            ):
                raw = next((f[k] for k in keys if k in f), None)
                if raw is not None and Decimal(str(raw)) == Decimal(str(raw)).to_integral_value():
                    ev[out] = int(Decimal(str(raw)))
            events.append(ev)
        return {"events": events}

    def _read_fx_snapshot(self, args: dict[str, Any]) -> dict[str, Any]:
        """The designated rate for the pair ON that date, like the ledger (no rate that day → refused)."""
        rows = [
            r
            for r in self.bundle["fx_rates"]
            if r["base"] == args["base"] and r["quote"] == args["quote"] and r["as_of"][:10] == args["as_of_date"]
        ]
        if not rows:
            raise KeyError(f"{args['base']}/{args['quote']}@{args['as_of_date']}")
        r = max(rows, key=lambda x: (x["as_of"], x["rate_id"]))
        return {
            "rate_id": r["rate_id"],
            "base": r["base"],
            "quote": r["quote"],
            "rate": r["rate"],
            "rate_source": r["source"],
            "as_of": r["as_of"] + "T16:00:00Z" if len(r["as_of"]) == 10 else r["as_of"],
            "record_version": 1,
        }

    def _read_evidence(self, args: dict[str, Any]) -> dict[str, Any]:
        """Like the ledger (OM-04 ReadService): content = canonical JSON of everything the record says (kind,
        fields, source system, receipt time, text); content_sha256 hashes exactly that string. Untrusted (§10)."""
        e = self._evidence[args["record_id"]]
        record = {
            "kind": e["kind"],
            "fields": e.get("fields", {}),
            "source_system": e.get("source_system"),
            "received_at": e.get("received_at"),
            "text": e.get("text"),
        }
        content = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return {
            "record_id": e["record_id"],
            "version": e["version"],
            "kind": e["kind"],
            "untrusted": True,
            "content": content,
            "content_sha256": "sha256:" + hashlib.sha256(content.encode()).hexdigest(),
        }

    def _get_action_status(self, args: dict[str, Any]) -> dict[str, Any]:
        for r in self.commits.values():
            if r["action_id"] == args["action_id"]:
                return r
        raise KeyError(args["action_id"])

    def _get_approval_status(self, args: dict[str, Any]) -> dict[str, Any]:
        action = self.held[args["approval_id"]]
        status = self.approval_statuses.pop(0) if self.approval_statuses else "PENDING"
        if status == "APPROVED":  # ADR-021 Execute: nothing commits here; the agent's re-proposal consumes it
            self.approved.add(_digest(action))
        return {"approval_id": args["approval_id"], "status": status, "action_digest": _sha(action)}

    # ---- writes ------------------------------------------------------------------------------------------
    def _receipt(self, action: dict[str, Any], decision: str, **extra: Any) -> dict[str, Any]:
        r = {
            "receipt_version": "1.0",
            "receipt_id": _uuid("receipt", action["idempotency_key"], decision),
            "action_id": action["action_id"],
            "action_digest": _sha({k: action[k] for k in sorted(action) if k not in ("action_id", "request_id")}),
            "decision": decision,
            "policy_decision_id": _uuid("policy", action["idempotency_key"]),
            "policy_bundle_hash": _sha("fake-policy"),
            "evidence_validation": "VALID",
            "previous_receipt_hash": self._prev_receipt,
            "issued_at": "2026-03-02T17:00:00Z",
            **extra,
        }
        r["receipt_hash"] = _sha(r)
        self._prev_receipt = r["receipt_hash"]
        return r

    def _commit(self, action: dict[str, Any]) -> dict[str, Any]:
        key = action["idempotency_key"]
        if key in self.commits:
            return self.commits[key]
        bid = action["break_id"]
        cls = action["parameters"].get("classification") if action["type"] == "CLASSIFY" else None
        self.status[bid] = STATUS_AFTER[(action["type"], cls)]
        self.state_version[bid] += 1
        receipt = self._receipt(action, "EXECUTED", ledger_transaction_id=_uuid("tx", key))
        self.commits[key] = receipt
        return receipt

    def _write(self, tool: str, action: dict[str, Any]) -> ToolResult:
        key = action.get("idempotency_key")
        if key in self.commits:  # idempotent replay: same receipt, no second effect
            return ToolResult(tool, 200, self.commits[key])
        n = self.write_attempts
        self.write_attempts += 1
        if _digest(action) in self.approved:  # ADR-021 Execute: the approved re-proposal commits (single use)
            self.approved.discard(_digest(action))
            return ToolResult(tool, 201, self._commit(action))
        scripted = self.write_script.get(n)
        if scripted is not None:
            result = scripted(self, tool, action)
            if result is not None:
                return result
        bid = action["break_id"]
        if bid not in self.status:
            return error(tool, "DOMAIN_INVALID", "unknown break", action.get("request_id"))
        if self.status[bid] in ("RESOLVED", "ESCALATED"):
            return error(tool, "STATE_CONFLICT", "break is closed", action.get("request_id"))
        if action.get("expected_state_version") != self.state_version[bid]:
            return error(tool, "STATE_CONFLICT", "expected_state_version is stale", action.get("request_id"))
        return ToolResult(tool, 201, self._commit(action))

    # ---- helpers for scripted answers ----------------------------------------------------------------------
    def hold_for_review(self, tool: str, action: dict[str, Any]) -> ToolResult:
        approval_id = _uuid("approval", action["idempotency_key"])
        self.held[approval_id] = action
        return ToolResult(tool, 202, self._receipt(action, "REVIEW_REQUIRED", approval_id=approval_id))


def deny(code: str) -> Script:
    def _s(fake: FakeToolClient, tool: str, action: dict[str, Any]) -> ToolResult:
        return error(tool, code, f"scripted {code}", action.get("request_id"))

    return _s


def review(fake: FakeToolClient, tool: str, action: dict[str, Any]) -> ToolResult:
    return fake.hold_for_review(tool, action)


def crash_after_commit(fake: FakeToolClient, tool: str, action: dict[str, Any]) -> ToolResult:
    fake._commit(action)
    raise Crash("process died after the server committed")


def _digest(action: dict[str, Any]) -> str:
    """ADR-011/ADR-021 action digest as the fake models it: the payload without the per-call ids."""
    return _sha({k: action[k] for k in sorted(action) if k not in ("action_id", "request_id", "idempotency_key")})
