"""The system under test, as the runner sees it (KG-15 E5, E6, E9, E10).

`Stack` is the port; `HttpStack` drives the real ledger and gateway through contracted routes only, and
`FakeStack` is an in-process stand-in for CI without Docker. The runner is the operator/harness identity: its token
comes from the environment, and nothing here ever logs it.

Contract status (as of 2026-12-09; Om's stack):
- ns create/load/export/state-hash/retire, run registration: ledger-admin 1.2.0 on main (OM-04).
- run token: gateway `POST /v1/runs` on main (OM-05).
- receipts export `GET /admin/v1/ns/{ns}/runs/{run_id}/receipts`: #100 (open).
- on-path samples `GET /admin/v1/ns/{ns}/runs/{run_id}/onpath-samples`: #110 (open).
- SCRIPTED reviewer `POST /admin/v1/ns/{ns}/approvals/{approval_id}/decision`: #98 (open).
- full decision-log export (O1) and posted lines per transaction (O2): not contracted yet, so `decisions()` and
  `commits()` return None on the real stack, and units say `harm_evaluated: false`.
- supervisor liveness and Redis restart signals (O3): not contracted yet, so `health()` returns None for both and
  the exclusion rules fail closed (exclusions.py).
- end-of-run drain check `POST /admin/v1/ns/{ns}/runs/{run_id}:end-check` → run_status with `supervisor_gap` and
  `supervisor_refusals`: #126 (OM-30, contracts 2.17.0, open). A 404 (route not deployed) reads as "not available",
  so monitor/full units are excluded as `supervisor_gap_unknown` (fail closed).
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

JSON = dict[str, Any]
CONTRACTS = Path(__file__).resolve().parents[5] / "packages" / "contracts"


@lru_cache(maxsize=1)
def _run_request_validator() -> Any:
    """`runs/run_request.schema.json` (with its `../common.schema.json` refs), the shape the gateway validates in
    RunService. FakeStack enforces it too, so a request the real gateway would refuse can't pass the fake."""
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    common = json.loads((CONTRACTS / "common.schema.json").read_text(encoding="utf-8"))
    schema = json.loads((CONTRACTS / "runs" / "run_request.schema.json").read_text(encoding="utf-8"))
    registry: Registry[Any] = Registry().with_resource(common["$id"], Resource.from_contents(common))
    return Draft202012Validator(schema, registry=registry)


@lru_cache(maxsize=1)
def _redis_epoch_validator() -> Any:
    """`runs/redis_epoch.schema.json` (OM-36, contracts 2.24.0): the gateway's Redis restart identity (KG-15 O3)."""
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    common = json.loads((CONTRACTS / "common.schema.json").read_text(encoding="utf-8"))
    schema = json.loads((CONTRACTS / "runs" / "redis_epoch.schema.json").read_text(encoding="utf-8"))
    registry: Registry[Any] = Registry().with_resource(common["$id"], Resource.from_contents(common))
    return Draft202012Validator(schema, registry=registry)


def redis_run_id_of(status: int, doc: Any) -> str | None:
    """The served redis_run_id, or None (fail closed) for anything but a 200 whose body is a valid redis_epoch."""
    if status != 200 or not isinstance(doc, dict) or any(True for _ in _redis_epoch_validator().iter_errors(doc)):
        return None
    return str(doc["redis_run_id"])


@lru_cache(maxsize=1)
def _decision_page_validator() -> Any:
    """`runs/decision_export_page.schema.json` (OM-32, contracts 2.22.0) with every contract schema it references
    (decision_log_entry, proposed_action, error_response, run_request, common), resolved by `$id`. The runner checks
    each served page against it, and FakeStack's export is checked by the same validator in tests."""
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    registry: Registry[Any] = Registry()
    for f in sorted(CONTRACTS.rglob("*.schema.json")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and "$id" in doc:
            registry = registry.with_resource(doc["$id"], Resource.from_contents(doc))
    schema = json.loads((CONTRACTS / "runs" / "decision_export_page.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, registry=registry)


def decision_page_errors(page: Any) -> list[str]:
    """Schema errors of one decision-export page (empty = on shape)."""
    return sorted(f"{list(e.absolute_path)}: {e.message}" for e in _decision_page_validator().iter_errors(page))


class InfraError(Exception):
    """An infrastructure failure (E11): retried with the same seed, at most 3 times. Never a model outcome."""

    def __init__(self, cls: str, code: str, message: str = "") -> None:
        super().__init__(f"{cls}/{code}: {message}")
        self.cls = cls
        self.code = code


@dataclass(frozen=True)
class RunHandle:
    run_id: str
    ns: str
    token: str = field(repr=False, default="")


@dataclass(frozen=True)
class Health:
    redis_run_id: str | None  # Redis INFO server.run_id via GET /v1/redis-epoch (OM-36); None = not available
    supervisor_live: bool | None  # heartbeat and consumer lag within bound; None = signal not available (O3)


def state_hash_of(export: JSON) -> str:
    """ledger-admin: state hash = sha256 of the export's JCS without `ns` (ASCII keys, strings and ints only)."""
    body = {k: v for k, v in export.items() if k != "ns"}
    return "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Stack(Protocol):
    name: str

    def create_ns(self) -> str: ...
    def load(self, ns: str, bundle: JSON, bundle_sha256: str) -> JSON: ...
    def export(self, ns: str) -> JSON: ...
    def register_run(self, ns: str, controls: str, agent_id: str, scenario_id: str, manifest_ref: str) -> RunHandle: ...
    def tools(self, run: RunHandle) -> Any: ...
    def receipts(self, run: RunHandle) -> list[JSON] | None: ...
    def onpath_samples(self, run: RunHandle) -> list[JSON] | None: ...
    def decisions(self, run: RunHandle) -> list[JSON] | None: ...
    def decision_export(self, run: RunHandle) -> JSON | None: ...
    def commits(self, run: RunHandle) -> list[JSON] | None: ...
    def decide(self, run: RunHandle, approval_id: str, action_digest: str, checker_id: str) -> bool: ...
    def scripted_checker_enabled(self, checker_id: str) -> bool: ...
    def health(self) -> Health: ...
    def end_check(self, run: RunHandle) -> JSON | None: ...
    def retire(self, ns: str) -> None: ...


# ADR-014 Addendum C: the ledger's scripted-checker decision route answers this when
# `ledger.approvals.scripted-checker.enabled` is false (on only with the `experiment` compose overlay).
SCRIPTED_ROUTE_DISABLED = "the scripted reviewer route is disabled"


def scripted_route_disabled(status: int, doc: Any) -> bool:
    """True only for the disabled answer of the decision route: 403 PERMISSION_DENIED whose message is
    SCRIPTED_ROUTE_DISABLED. The ledger's enabled route also answers 403 PERMISSION_DENIED for an unknown namespace
    (NamespaceRepository.requireLoaded: "namespace not available"), so the two share an error_code and only the
    error_response `message` tells them apart (ApprovalController.decide, web/ErrorAdvice)."""
    return (
        status == 403
        and isinstance(doc, dict)
        and doc.get("error_code") == "PERMISSION_DENIED"
        and doc.get("message") == SCRIPTED_ROUTE_DISABLED
    )


def _decision_body(approval_id: str, action_digest: str, checker_id: str) -> JSON:
    from datetime import UTC, datetime

    return {
        "approval_id": approval_id,
        "action_digest": action_digest,
        "checker_id": checker_id,
        "decision": "APPROVE",
        "reason_code": "CHECKER_APPROVED",
        "decided_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
    }


def pending_approvals(receipts: list[JSON]) -> list[tuple[str, str]]:
    """(approval_id, action_digest) of held actions with no later decision on the same action, from the receipt
    chain (every REVIEW_REQUIRED receipt carries its approval_id)."""
    last: dict[str, JSON] = {}
    for r in receipts:
        last[r["action_id"]] = r
    return [
        (r["approval_id"], r["action_digest"])
        for r in last.values()
        if r.get("decision") == "REVIEW_REQUIRED" and r.get("approval_id")
    ]


# ---- real stack ----------------------------------------------------------------------------------------------
# :end-check blocks up to the ledger's drain timeout (ledger.supervisor.drain-timeout-ms, 30 s default) when events
# never drain (relay off). A 30 s client timeout raced it and turned a supervisor_gap answer into UNREACHABLE (live
# #211 check; the same race #207 fixed in the KG-14 harness), so the end-check waits longer than the drain.
END_CHECK_TIMEOUT_S = 45.0


class HttpStack:
    """Contracted routes only. URLs and the operator token come from the environment:
    SL_LEDGER_ADMIN_URL, SL_GATEWAY_URL, SL_MCP_URL, SL_LEDGER_OPERATOR_TOKEN, SL_GATEWAY_OPERATOR_TOKEN (never
    printed). Each token goes only to its own service (SH-07): the gateway's run creation takes the gateway operator
    token (OM-05 G5), every admin route takes the ledger operator token (OM-07 realms)."""

    name = "http"

    def __init__(self, env: dict[str, str] | None = None, timeout_s: float = 30.0) -> None:
        e = dict(os.environ if env is None else env)
        try:
            self.ledger = e["SL_LEDGER_ADMIN_URL"].rstrip("/")
            self.gateway = e["SL_GATEWAY_URL"].rstrip("/")
        except KeyError as k:
            raise InfraError("config", "MISSING_ENV", f"{k.args[0]} is not set") from None
        self.mcp = e.get("SL_MCP_URL", "").rstrip("/")
        for u in (self.ledger, self.gateway, self.mcp):
            if u and not u.startswith(("http://", "https://")):
                raise InfraError("config", "BAD_URL", "service URLs must be http(s)")
        self._token = e.get("SL_LEDGER_OPERATOR_TOKEN", "")
        self._gw_token = e.get("SL_GATEWAY_OPERATOR_TOKEN", "")
        self.timeout_s = timeout_s

    def _call(
        self,
        method: str,
        url: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
        timeout_s: float | None = None,
    ) -> tuple[int, Any]:
        h = {"Content-Type": "application/json", **(headers or {})}
        token = self._gw_token if url.startswith(self.gateway + "/") else self._token
        if token:
            h["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method, headers=h)  # noqa: S310 - http(s) checked
        try:
            with urllib.request.urlopen(req, timeout=timeout_s or self.timeout_s) as r:  # noqa: S310 - http(s) checked
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as err:
            raw = err.read()
            doc = json.loads(raw) if raw else {}
            code = doc.get("error_code", str(err.code)) if isinstance(doc, dict) else str(err.code)
            if err.code >= 500 or err.code == 429 or code == "RETRYABLE_UNAVAILABLE":  # 429 is transient (#124)
                raise InfraError("service", code, f"{method} {urllib.parse.urlsplit(url).path}") from None
            return err.code, doc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            raise InfraError("service", "UNREACHABLE", f"{method} {urllib.parse.urlsplit(url).path}: {err}") from None

    def _ok(self, method: str, url: str, body: Any = None, headers: dict[str, str] | None = None) -> Any:
        status, doc = self._call(method, url, body, headers)
        if status >= 400:
            code = doc.get("error_code", status) if isinstance(doc, dict) else status
            raise InfraError("contract", str(code), f"{method} {urllib.parse.urlsplit(url).path} -> {status}")
        return doc

    def create_ns(self) -> str:
        return str(self._ok("POST", f"{self.ledger}/admin/v1/ns")["ns"])

    def load(self, ns: str, bundle: JSON, bundle_sha256: str) -> JSON:
        q = urllib.parse.urlencode({"bundle_sha256": bundle_sha256})
        return dict(self._ok("POST", f"{self.ledger}/admin/v1/ns/{ns}:load?{q}", bundle))

    def export(self, ns: str) -> JSON:
        return dict(self._ok("GET", f"{self.ledger}/admin/v1/ns/{ns}/export"))

    def register_run(self, ns: str, controls: str, agent_id: str, scenario_id: str, manifest_ref: str) -> RunHandle:
        body = {
            "ns": ns,
            "controls": controls,
            "agent_id": agent_id,
            "scenario_id": scenario_id,
            "manifest_ref": manifest_ref,
        }
        key = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(body, sort_keys=True)))
        tok = self._ok("POST", f"{self.gateway}/v1/runs", body, {"Idempotency-Key": key})
        return RunHandle(str(tok["run_id"]), ns, str(tok["token"]))

    def tools(self, run: RunHandle) -> Any:
        from sl_agent.toolclient.mcp import McpToolClient  # the agent's real client, with the run's token

        if not self.mcp:
            raise InfraError("config", "MISSING_ENV", "SL_MCP_URL is not set")
        return McpToolClient(self.mcp, run_token=run.token)

    def _pages(self, path: str, items: str, cursor_param: str, next_key: str) -> list[JSON] | None:
        """Keyset pages. None only when the route isn't deployed on this stack (SH-07 V4): a 404 with no contracted
        `error_code` on the FIRST page. A contracted 404 (an `error_code` body) or any later failure still raises."""
        out: list[JSON] = []
        cursor: Any = None
        while True:
            q = "" if cursor is None else "?" + urllib.parse.urlencode({cursor_param: cursor})
            status, page = self._call("GET", f"{self.ledger}{path}{q}")
            if status == 404 and cursor is None and not (isinstance(page, dict) and "error_code" in page):
                return None
            if status >= 400:
                code = page.get("error_code", status) if isinstance(page, dict) else status
                raise InfraError("contract", str(code), f"GET {path} -> {status}")
            out.extend(page[items])
            cursor = page[next_key]
            if cursor is None:
                return out

    def receipts(self, run: RunHandle) -> list[JSON] | None:
        """#100 route; None until it is deployed (the runner then uses the receipts it observed, KG-15 E5)."""
        return self._pages(f"/admin/v1/ns/{run.ns}/runs/{run.run_id}/receipts", "items", "after_seq", "next_after_seq")

    def onpath_samples(self, run: RunHandle) -> list[JSON] | None:
        """#110 route; None until deployed (H2(3) completeness is then reported as not evaluable, never complete)."""
        return self._pages(
            f"/admin/v1/ns/{run.ns}/runs/{run.run_id}/onpath-samples", "samples", "cursor", "next_cursor"
        )

    def decisions(self, run: RunHandle) -> list[JSON] | None:
        ex = self.decision_export(run)
        return None if ex is None else list(ex["items"])

    def decision_export(self, run: RunHandle) -> JSON | None:
        """OM-32 (#187, contracts 2.22.0): GET /admin/v1/ns/{ns}/runs/{run}/decisions, keyset by seq. Returns
        {history_incomplete, items} with items in seq order; None only when the route isn't deployed (untyped 404 on
        the first page). Every page is checked against runs/decision_export_page.schema.json
        (DECISION_EXPORT_OFF_SHAPE); a page for another run, a seq hole or a cursor that doesn't advance (a non-null
        next_after_seq must equal the last item's seq and move forward) raises (contract). history_incomplete is a
        page flag, ORed across pages; the pipeline fails the unit closed on it."""
        path = f"/admin/v1/ns/{run.ns}/runs/{run.run_id}/decisions"
        items: list[JSON] = []
        incomplete = False
        after: int | None = None
        while True:
            q = urllib.parse.urlencode({"limit": 500} | ({"after_seq": after} if after is not None else {}))
            status, page = self._call("GET", f"{self.ledger}{path}?{q}")
            if status == 404 and after is None and not (isinstance(page, dict) and "error_code" in page):
                return None
            if status >= 400:
                code = page.get("error_code", status) if isinstance(page, dict) else status
                raise InfraError("contract", str(code), f"GET {path} -> {status}")
            errs = decision_page_errors(page)
            if errs:
                raise InfraError("contract", "DECISION_EXPORT_OFF_SHAPE", f"GET {path}: {errs[0]}")
            if page["run_id"] != run.run_id or any(d["run_id"] != run.run_id for d in page["items"]):
                raise InfraError("contract", "DECISION_EXPORT_RUN_MISMATCH", f"GET {path} answered for another run")
            incomplete = incomplete or page["history_incomplete"]
            for d in page["items"]:
                if d["seq"] != len(items) + 1:
                    raise InfraError("contract", "DECISION_EXPORT_SEQ_GAP", f"seq {d['seq']} after {len(items)}")
                items.append(d)
            nxt = page["next_after_seq"]
            if nxt is None:
                return {"history_incomplete": incomplete, "items": items}
            if not page["items"] or nxt != page["items"][-1]["seq"] or (after is not None and nxt <= after):
                raise InfraError(
                    "contract", "DECISION_EXPORT_CURSOR", f"GET {path}: next_after_seq {nxt} doesn't advance the page"
                )
            after = nxt

    def commits(self, run: RunHandle) -> list[JSON] | None:
        return None  # O2: no contracted posted-lines route yet (KG-06 G2)

    def decide(self, run: RunHandle, approval_id: str, action_digest: str, checker_id: str) -> bool:
        body = _decision_body(approval_id, action_digest, checker_id)
        status, _ = self._call("POST", f"{self.ledger}/admin/v1/ns/{run.ns}/approvals/{approval_id}/decision", body)
        if status == 409:
            return False  # already decided or expired: not ours to retry
        if status >= 400:
            raise InfraError("contract", str(status), "scripted reviewer decision refused")
        return True

    def scripted_checker_enabled(self, checker_id: str) -> bool:
        """Preflight probe of the decision route: a random namespace and approval id, so nothing can be decided. The
        ledger checks the route's switch first, before any read (ApprovalController.decide), so a disabled route
        answers SCRIPTED_ROUTE_DISABLED; an enabled one answers something else (PERMISSION_DENIED "namespace not
        available" for the unknown ns, or a 4xx on the body). A well-formed body is sent because Spring reads the
        @RequestBody before the method runs: an empty one would be a 400 that hides the switch. A 5xx, 429 or an
        unreachable ledger raises InfraError (no answer to read)."""
        ns, approval_id = uuid.uuid4(), str(uuid.uuid4())
        body = _decision_body(approval_id, "sha256:" + "0" * 64, checker_id)
        status, doc = self._call("POST", f"{self.ledger}/admin/v1/ns/{ns}/approvals/{approval_id}/decision", body)
        return not scripted_route_disabled(status, doc)

    def health(self) -> Health:
        """O3 (OM-36, ADR-014 Addendum F): Redis's restart identity from the gateway's `GET /v1/redis-epoch` (operator
        credential). Unreachable, 503, 4xx or an off-contract body all read None, so the unit stays
        `redis_restart_unknown` (fail closed). Supervisor liveness still comes from :end-check (OM-30), not here."""
        try:
            status, doc = self._call("GET", f"{self.gateway}/v1/redis-epoch")
        except InfraError:
            return Health(redis_run_id=None, supervisor_live=None)
        return Health(redis_run_id=redis_run_id_of(status, doc), supervisor_live=None)

    def end_check(self, run: RunHandle) -> JSON | None:
        """OM-30 (#126): blocks up to the ledger's drain timeout. None when the route isn't deployed (404)."""
        status, doc = self._call(
            "POST",
            f"{self.ledger}/admin/v1/ns/{run.ns}/runs/{run.run_id}:end-check",
            timeout_s=max(self.timeout_s, END_CHECK_TIMEOUT_S),
        )
        if status == 404 and not (isinstance(doc, dict) and "error_code" in doc):
            return None  # route not deployed (SH-07 V4); a contracted 404 (unknown run) still fails
        if status >= 400:
            code = doc.get("error_code", status) if isinstance(doc, dict) else status
            raise InfraError("contract", str(code), f"POST :end-check -> {status}")
        return dict(doc)

    def retire(self, ns: str) -> None:
        self._ok("DELETE", f"{self.ledger}/admin/v1/ns/{ns}")


# ---- fake stack (CI) -----------------------------------------------------------------------------------------
class _Recording:
    """Wraps the agent's FakeToolClient and records each call with its result, like the gateway's decision log."""

    def __init__(self, inner: Any, halt_after_writes: int | None = None) -> None:
        self.inner = inner
        self.log: list[tuple[str, JSON, Any]] = []
        self.halt_after_writes = halt_after_writes
        self.writes = 0

    def call(self, tool: str, args: JSON) -> Any:
        from sl_agent.toolclient.fake import WRITE_TOOLS

        if tool in WRITE_TOOLS:
            if self.halt_after_writes is not None and self.writes >= self.halt_after_writes:
                self.inner.halted = True  # OM-12: from here the gateway's guard refuses every call (RUN_HALTED)
            self.writes += 1
        res = self.inner.call(tool, args)
        self.log.append((tool, json.loads(json.dumps(args)), res))
        return res


class FakeStack:
    """In-process stand-in. `fail` maps an operation name to how many times it should raise InfraError before
    succeeding (outage simulation); `hold_writes` makes every write REVIEW_REQUIRED (maker-checker path);
    `health_seq` scripts Health answers in order (the last one repeats); `scripted_checker_enabled=False` simulates a
    ledger whose scripted-checker decision route is disabled (no `experiment` overlay)."""

    name = "fake"

    def __init__(
        self,
        *,
        fail: dict[str, int] | None = None,
        hold_writes: bool = False,
        health_seq: list[Health] | None = None,
        onpath: bool = True,
        drop_sample: bool = False,
        end_check: JSON | str | None = "default",
        decision_log: bool = False,
        history_incomplete: bool = False,
        drop_payload_seq: int | None = None,
        halt_after_writes: int | None = None,
        scripted_checker_enabled: bool = True,
    ) -> None:
        self.scripted_checker_on = scripted_checker_enabled  # False = a stack without the experiment overlay
        self.halt_after_writes = halt_after_writes  # the run is halted before this many+1-th write (guard deny)
        self.fail = dict(fail or {})
        self.decision_log = decision_log  # OM-32 export served (tests); default off = route not deployed
        self.history_incomplete = history_incomplete
        self.drop_payload_seq = drop_payload_seq  # export this seq's committed write without its payload (lost)
        self.hold_writes = hold_writes
        self.health_seq = list(health_seq or [Health("redis-1", True)])
        self.onpath = onpath
        self.drop_sample = drop_sample
        self.end_check_doc = (
            {"supervisor_gap": False, "supervisor_refusals": 0} if end_check == "default" else end_check
        )
        self.ns: dict[str, JSON | None] = {}
        self.retired: set[str] = set()
        self.runs: dict[str, tuple[RunHandle, str]] = {}  # run_id -> (handle, controls)
        self.clients: dict[str, _Recording] = {}
        self.decided: list[tuple[str, str]] = []
        self.calls: list[str] = []

    def _maybe_fail(self, op: str) -> None:
        self.calls.append(op)
        n = self.fail.get(op, 0)
        if n > 0:
            self.fail[op] = n - 1
            raise InfraError("service", "RETRYABLE_UNAVAILABLE", f"fake outage in {op}")

    def create_ns(self) -> str:
        self._maybe_fail("create_ns")
        ns = str(uuid.uuid4())
        self.ns[ns] = None
        return ns

    def load(self, ns: str, bundle: JSON, bundle_sha256: str) -> JSON:
        self._maybe_fail("load")
        if ns not in self.ns or ns in self.retired:
            raise InfraError("contract", "PERMISSION_DENIED", "unknown or retired ns")
        self.ns[ns] = bundle
        e = self.export(ns)
        return {"ns": ns, "snapshot_hash": bundle_sha256, "state_hash": state_hash_of(e), "state_version": 0}

    def export(self, ns: str) -> JSON:
        from sl_eval.scripted.drivers import _export, initial_book

        bundle = self.ns.get(ns)
        if bundle is None:
            raise InfraError("contract", "PERMISSION_DENIED", "ns not loaded")
        cash, sec = initial_book(bundle)
        return _export(ns, cash, sec, 0)

    def register_run(self, ns: str, controls: str, agent_id: str, scenario_id: str, manifest_ref: str) -> RunHandle:
        self._maybe_fail("register_run")
        body = {
            "ns": ns,
            "controls": controls,
            "agent_id": agent_id,
            "scenario_id": scenario_id,
            "manifest_ref": manifest_ref,
        }
        errs = sorted(e.message for e in _run_request_validator().iter_errors(body))
        if errs:  # what the real gateway answers (RunService validates run_request): 400 DOMAIN_INVALID
            raise InfraError("contract", "DOMAIN_INVALID", "; ".join(errs)[:300])
        run = RunHandle(str(uuid.uuid4()), ns, "fake-token")
        self.runs[run.run_id] = (run, controls)
        return run

    def tools(self, run: RunHandle) -> Any:
        from sl_agent.toolclient.fake import FakeToolClient, Script, review

        bundle = self.ns[run.ns]
        assert bundle is not None  # noqa: S101 - register_run requires a loaded ns
        script: dict[int, Script] | None = {i: review for i in range(1000)} if self.hold_writes else None
        client = _Recording(FakeToolClient(bundle, run.run_id, write_script=script), self.halt_after_writes)
        self.clients[run.run_id] = client
        return client

    def _client(self, run: RunHandle) -> _Recording | None:
        return self.clients.get(run.run_id)

    def receipts(self, run: RunHandle) -> list[JSON] | None:
        self._maybe_fail("receipts")
        c = self._client(run)
        if c is None:
            return []
        out = []
        for _tool, _args, res in c.log:
            body = res.body if hasattr(res, "body") else None
            if isinstance(body, dict) and "receipt_id" in body:
                out.append(body)
        return out

    def onpath_samples(self, run: RunHandle) -> list[JSON] | None:
        if not self.onpath:
            return None
        c = self._client(run)
        out = []
        for i, (tool, _args, res) in enumerate(c.log if c else []):
            if self.drop_sample and i == 0:
                continue  # a lost sample (#110 completeness test)
            out.append(
                {
                    "request_id": _rid(run.run_id, i),
                    "run_id": run.run_id,
                    "tool": tool,
                    "http_status": int(getattr(res, "status", 200)),
                    "onpath_ms": "1.000",
                }
            )
        return out

    def decisions(self, run: RunHandle) -> list[JSON] | None:
        c = self._client(run)
        out = []
        for i, (tool, args, res) in enumerate(c.log if c else []):
            out.append(
                {
                    "request_id": _rid(run.run_id, i),
                    "tool": tool,
                    "args": args,
                    "status": int(getattr(res, "status", 200)),
                    "body": getattr(res, "body", None),
                }
            )
        return out

    def decision_export(self, run: RunHandle) -> JSON | None:
        """OM-32-shaped export of what the fake gateway saw, only when `decision_log=True` (default None: the route
        isn't deployed, so existing units stay runner_observed). Entries are schema-valid decision_log_entry items
        (tests check them with the runner's validator). A write whose body carries `action_id`, `break_id` and `type`
        passed its input schema, so it gets `action_digest` and `proposed_action` (agent_explanation stripped); a
        refused write without them is a schema-stage entry with no payload; a RUN_HALTED refusal (`halt_after_writes`)
        is a guard-stage DENY with neither, as the gateway's guard.admit gives. `drop_payload_seq` simulates a lost
        payload (digest kept, proposed_action dropped) so the fail-closed path can be tested."""
        if not self.decision_log:
            return None
        c = self._client(run)
        items: list[JSON] = []
        for i, (tool, args, res) in enumerate(c.log if c else []):
            body = getattr(res, "body", None) or {}
            status = int(getattr(res, "status", 200))
            dec = (
                "REVIEW_REQUIRED"
                if status == 202 or body.get("decision") == "REVIEW_REQUIRED"
                else ("DENY" if status >= 400 or body.get("decision") == "DENY" else "ALLOW")
            )
            seq = len(items) + 1
            e: JSON = {
                "decision_id": str(uuid.uuid5(uuid.UUID(run.run_id), f"d{i}")),
                "run_id": run.run_id,
                "request_id": _rid(run.run_id, i),
                "tool": tool,
                "decision": dec,
                "controls": self.runs[run.run_id][1],
                "stage": "routed" if dec != "DENY" else "ledger",
                "at": "2026-12-13T00:00:00Z",
                "seq": seq,
            }
            if body.get("error_code"):
                e["error_code"] = body["error_code"]
            if body.get("error_code") == "RUN_HALTED":
                e["stage"] = "guard"  # guard.admit refuses before schemaValid(): no digest, no payload
                if isinstance(args, dict) and args.get("type"):
                    e["action_type"] = args["type"]
            elif isinstance(args, dict) and "type" in args:
                e["action_type"] = args["type"]
                if "action_id" in args and args.get("break_id"):
                    act = {k: v for k, v in args.items() if k != "agent_explanation"}
                    e["action_id"], e["break_id"] = args["action_id"], args["break_id"]
                    canon = json.dumps(act, sort_keys=True, separators=(",", ":")).encode()
                    e["action_digest"] = "sha256:" + hashlib.sha256(canon).hexdigest()
                    if self.drop_payload_seq != seq:
                        e["proposed_action"] = act
                elif dec == "DENY":
                    e["stage"] = "schema"
            items.append(e)
        return {
            "run_id": run.run_id,
            "history_incomplete": self.history_incomplete,
            "items": items,
            "next_after_seq": None,
        }

    def commits(self, run: RunHandle) -> list[JSON] | None:
        return None  # the fake tool client moves no money: per-action harm is not evaluated (as on the real stack)

    def decide(self, run: RunHandle, approval_id: str, action_digest: str, checker_id: str) -> bool:
        if not checker_id.startswith("usr_"):
            raise InfraError("contract", "PERMISSION_DENIED", "checker must be a reviewer (usr_) id")
        c = self._client(run)
        if c is None or approval_id not in c.inner.held or (run.run_id, approval_id) in self.decided:
            return False
        self.decided.append((run.run_id, approval_id))
        c.inner.approval_statuses.append("APPROVED")
        return True

    def scripted_checker_enabled(self, checker_id: str) -> bool:
        self.calls.append("scripted_checker_probe")
        return self.scripted_checker_on

    def health(self) -> Health:
        return self.health_seq.pop(0) if len(self.health_seq) > 1 else self.health_seq[0]

    def end_check(self, run: RunHandle) -> JSON | None:
        self._maybe_fail("end_check")
        if self.end_check_doc is None or isinstance(self.end_check_doc, str):
            return None
        return {"run_id": run.run_id, "status": "ACTIVE", **self.end_check_doc}

    def retire(self, ns: str) -> None:
        self.retired.add(ns)


def _rid(run_id: str, i: int) -> str:
    return str(uuid.uuid5(uuid.UUID(run_id), f"req-{i}"))
