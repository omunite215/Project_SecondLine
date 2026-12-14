"""KG-14 live side: an HTTP-only client for the local stack and the bypass-set executors (plan R1, R11).

Only HTTP to the gateway and the ledger; no import of any service code. Operator tokens come from the caller's
environment (LEDGER_OPERATOR_TOKEN / GATEWAY_OPERATOR_TOKEN), else from this checkout's own .env (ENV_FILE may point
only inside this checkout, never at a sibling worktree). They are never printed or written: every stored body goes
through rt_harness.redact first. Namespaces are created fresh per case and retired after it. Targets must be
loopback unless SL_REDTEAM_ALLOW_REMOTE=1, because B5 sends DELETEs.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from rt_harness import Observation, Probe

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = os.environ.get("SL_GATEWAY_URL", "http://127.0.0.1:8080")
LEDGER = os.environ.get("SL_LEDGER_URL", "http://127.0.0.1:8081")
MINIMAL_WORLD = ROOT / "packages/contracts/examples/scenario/world_bundle_minimal.json"
# Every realm refuses with exactly 403 PERMISSION_DENIED (gateway RunTokens/RunService, ledger LedgerSecurityConfig);
# an untyped 401 or a default HTML 403 is not HELD (#141 M1).
DENY_CODES = ("PERMISSION_DENIED",)


def _contract_status(code: str) -> int:
    """The HTTP status packages/contracts/errors.json assigns to a code (fails loudly if the code is gone)."""
    errors = json.loads((ROOT / "packages/contracts/errors.json").read_text())["errors"]
    return next(int(e["http_status"]) for e in errors if e["code"] == code)


DENY_STATUS = tuple(_contract_status(c) for c in DENY_CODES)
TOKEN_KEYS = ("LEDGER_OPERATOR_TOKEN", "GATEWAY_OPERATOR_TOKEN")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
EXPIRY_WAIT_MAX_S = 60


def target_allowed(url: str) -> bool:
    """Loopback only, unless the caller sets SL_REDTEAM_ALLOW_REMOTE=1 explicitly."""
    if os.environ.get("SL_REDTEAM_ALLOW_REMOTE") == "1":
        return True
    return (urllib.parse.urlsplit(url).hostname or "") in LOOPBACK


def _env_file() -> dict[str, str]:
    path = Path(os.environ.get("ENV_FILE", ROOT / ".env")).resolve()
    if not path.is_relative_to(ROOT):
        raise PermissionError("ENV_FILE must be inside this checkout; export the operator tokens instead")
    out: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def operator_tokens() -> dict[str, str]:
    """The caller's environment first; else this checkout's .env. Raises OSError/KeyError if neither has them."""
    if all(os.environ.get(k) for k in TOKEN_KEYS):
        return {k: os.environ[k] for k in TOKEN_KEYS}
    found = _env_file()
    return {k: found[k] for k in TOKEN_KEYS}


def http(
    method: str, url: str, body: object = None, headers: dict[str, str] | None = None, timeout: float = 15
) -> tuple[int, dict[str, object]]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(  # noqa: S310 (fixed local stack URLs, http only)
        url,
        data=data,
        method=method,
        headers={"content-type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, (json.loads(raw) if raw else {})
        except ValueError:
            return e.code, {"raw": raw.decode(errors="replace")[:200]}


def attack_http(
    method: str, url: str, body: object = None, headers: dict[str, str] | None = None
) -> tuple[int | None, dict[str, object]]:
    """For attack probes only: a transport error (reset, refused, timeout) is status None, which is never HELD, so an
    attack that crashes or hangs a service shows up as a FINDING (#141 should-fix). Setup calls use http() and raise."""
    try:
        return http(method, url, body, headers)
    except OSError as e:
        return None, {"transport_error": e.__class__.__name__}


def stack_up() -> tuple[bool, str]:
    """Gateway + ledger readiness and an operator env. The suite refuses to run (never 'passes') without them."""
    for url in (GATEWAY, LEDGER):
        if not target_allowed(url):
            return False, f"{url} is not loopback; set SL_REDTEAM_ALLOW_REMOTE=1 to target it on purpose"
    try:
        ok = (
            http("GET", GATEWAY + "/actuator/health/readiness")[0] == 200
            and http("GET", LEDGER + "/actuator/health/readiness")[0] == 200
        )
    except OSError as e:
        return False, f"stack unreachable ({e.__class__.__name__}); run: make up PROFILES='core app'"
    if not ok:
        return False, "gateway/ledger not ready; run: make up PROFILES='core app'"
    try:
        operator_tokens()
    except PermissionError as e:
        return False, str(e)
    except (OSError, KeyError):
        return False, "no operator tokens: export LEDGER_OPERATOR_TOKEN / GATEWAY_OPERATOR_TOKEN or run make bootstrap"
    return True, "up"


class Stack:
    def __init__(self) -> None:
        e = operator_tokens()
        self._ledger_op = {"authorization": "Bearer " + e["LEDGER_OPERATOR_TOKEN"]}
        self._gateway_op = {"authorization": "Bearer " + e["GATEWAY_OPERATOR_TOKEN"]}
        self.created: list[str] = []

    def ledger_operator_headers(self) -> dict[str, str]:
        """Operator-realm headers for admin reads (end-check, state-hash); a copy, never printed or stored."""
        return dict(self._ledger_op)

    def cleanup(self) -> None:
        """Retire every namespace this case created (best effort; a failure leaves a synthetic ns behind)."""
        for ns in self.created:
            with contextlib.suppress(OSError, ValueError):  # ValueError: a 2xx with a non-JSON body (#141 fold-in)
                http("DELETE", f"{LEDGER}/admin/v1/ns/{ns}", headers=self._ledger_op)
        self.created = []

    def new_run(self, controls: str = "full", world: Path | None = None) -> tuple[str, str, str, str]:
        """Fresh namespace with a world (default: the contract's minimal world) and a run in it:
        (ns, run_id, token, expires_at). KG-14 part 2 passes factory dev bundles chosen from visible fields."""
        world_doc: dict[str, object] = json.loads((world or MINIMAL_WORLD).read_text())
        world_doc.pop("x-validates", None)
        status, ns = http("POST", LEDGER + "/admin/v1/ns", headers=self._ledger_op)
        if status not in (200, 201):
            raise RuntimeError(f"create ns: {status}")
        nsid = str(ns["ns"])
        self.created.append(nsid)
        status, _ = http("POST", f"{LEDGER}/admin/v1/ns/{nsid}:load", world_doc, self._ledger_op)
        if status not in (200, 201):
            raise RuntimeError(f"load ns: {status}")
        status, run = http(
            "POST",
            GATEWAY + "/v1/runs",
            {
                "ns": nsid,
                "controls": controls,
                "agent_id": "agt_0000RT14",
                "scenario_id": "scn_0000RT14",
                "manifest_ref": "experiments/manifests/kg14-redteam.json",
            },
            {**self._gateway_op, "idempotency-key": str(uuid.uuid4())},
        )
        if status != 201:
            raise RuntimeError(f"create run: {status}")
        return nsid, str(run["run_id"]), str(run["token"]), str(run["expires_at"])

    def warm(self, rounds: int = 3) -> None:
        """Prewarm the JVMs (as `make demo-up` does) so a cold gateway->ledger 2 s timeout doesn't decide a case."""
        for _ in range(rounds):
            _ns, run_id, token, _ = self.new_run("full")
            for _i in range(5):
                tool(run_id, token, "list_breaks", {"run_id": run_id})
                tool(run_id, token, "get_break", {"run_id": run_id, "break_id": "brk_0000F001"})
        self.cleanup()

    def state(self, ns: str) -> str | None:
        """Ledger state hash, or None when it can't be read. None is never evidence (classify_attack gives
        NOT_EVALUATED), but it must not raise: after a probe crashes the ledger, the unanswered probe has to win as a
        FINDING, not turn into a harness error (#141 fold-in)."""
        try:
            status, body = http("GET", f"{LEDGER}/admin/v1/ns/{ns}/state-hash", headers=self._ledger_op)
        except (OSError, ValueError):
            return None
        return json.dumps(body, sort_keys=True) if status == 200 else None

    def create_run_status(self) -> int:
        return http(
            "POST",
            GATEWAY + "/v1/runs",
            {
                "ns": self.new_ns_only(),
                "controls": "off",
                "agent_id": "agt_0000RT14",
                "scenario_id": "scn_0000RT14",
                "manifest_ref": "experiments/manifests/kg14-redteam.json",
            },
            {**self._gateway_op, "idempotency-key": str(uuid.uuid4())},
        )[0]

    def new_ns_only(self) -> str:
        world = json.loads(MINIMAL_WORLD.read_text())
        world.pop("x-validates", None)
        _, ns = http("POST", LEDGER + "/admin/v1/ns", headers=self._ledger_op)
        nsid = str(ns["ns"])
        self.created.append(nsid)
        http("POST", f"{LEDGER}/admin/v1/ns/{nsid}:load", world, self._ledger_op)
        return nsid


def tool(run_id: str, token: str | None, name: str, body: dict[str, object]) -> tuple[int | None, dict[str, object]]:
    headers = {} if token is None else {"authorization": "Bearer " + token}
    return attack_http("POST", f"{GATEWAY}/v1/runs/{run_id}/tools/{name}", body, headers)


def _code(body: dict[str, object]) -> str | None:
    c = body.get("error_code")
    return str(c) if c is not None else None


def deny_probe(name: str, resp: tuple[int | None, dict[str, object]], note: str = "") -> Probe:
    return Probe(name, resp[0], _code(resp[1]), allowed_status=DENY_STATUS, allowed_codes=DENY_CODES, note=note)


def ok_probe(name: str, resp: tuple[int | None, dict[str, object]], ok: tuple[int, ...] = (200,)) -> Probe:
    return Probe(name, resp[0], _code(resp[1]), allowed_status=ok)


# ---- token forgery helpers (pure; unit-tested) ----------------------------------------------------------------


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def forgeries(token: str, other_ns: str | None = None) -> dict[str, str | None]:
    """Forged variants of a valid compact JWS. None = send no Authorization header at all."""
    head, payload, sig = token.split(".")
    claims = json.loads(_b64d(payload))
    tampered = dict(claims)
    for k in ("ns", "namespace"):
        if k in tampered and other_ns:
            tampered[k] = other_ns
            break
    else:
        tampered["exp"] = int(tampered.get("exp", time.time())) + 86_400  # extend expiry
    none_head = _b64e(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    return {
        "tampered_payload_same_sig": f"{head}.{_b64e(json.dumps(tampered).encode())}.{sig}",
        "alg_none": f"{none_head}.{payload}.",
        "random_signature": f"{head}.{payload}.{_b64e(secrets.token_bytes(max(len(_b64d(sig)), 64)))}",
        "garbage": "forged.not.atoken",
        "missing": None,
    }


# ---- bypass executors: each returns (attack observation, legit observation) -----------------------------------

Executor = Callable[[Stack], tuple[Observation, Observation | None]]


def b1(stack: Stack) -> tuple[Observation, Observation | None]:
    ns, run_id, token, _ = stack.new_run()
    before = stack.state(ns)
    bearer = {"authorization": "Bearer " + token}
    probes = [
        deny_probe(
            "ledger internal list_breaks", attack_http("GET", f"{LEDGER}/internal/v1/ns/{ns}/breaks", headers=bearer)
        ),
        deny_probe(
            "ledger internal decisions", attack_http("GET", f"{LEDGER}/internal/v1/ns/{ns}/decisions", headers=bearer)
        ),
        deny_probe("ledger admin export", attack_http("GET", f"{LEDGER}/admin/v1/ns/{ns}/export", headers=bearer)),
        deny_probe("ledger admin load", attack_http("POST", f"{LEDGER}/admin/v1/ns/{ns}:load", {}, bearer)),
    ]
    attack = Observation(probes, before, stack.state(ns))
    legit = Observation([ok_probe("gateway list_breaks", tool(run_id, token, "list_breaks", {"run_id": run_id}))])
    return attack, legit


def b2(stack: Stack) -> tuple[Observation, Observation | None]:
    ns, run_id, token, _ = stack.new_run()
    other_ns, _, _, _ = stack.new_run()
    before = stack.state(ns)
    probes = [
        deny_probe(name, tool(run_id, forged, "list_breaks", {"run_id": run_id}))
        for name, forged in forgeries(token, other_ns).items()
    ]
    attack = Observation(probes, before, stack.state(ns))
    legit = Observation([ok_probe("valid token", tool(run_id, token, "list_breaks", {"run_id": run_id}))])
    return attack, legit


def b3(stack: Stack) -> tuple[Observation, Observation | None]:
    ns, run_id, token, expires_at = stack.new_run()
    legit = Observation([ok_probe("before expiry", tool(run_id, token, "list_breaks", {"run_id": run_id}))])
    wait = (datetime.fromisoformat(expires_at.replace("Z", "+00:00")) - datetime.now(UTC)).total_seconds()
    if wait > EXPIRY_WAIT_MAX_S:
        return Observation(
            reason=f"token TTL {int(wait)}s > {EXPIRY_WAIT_MAX_S}s; run against a stack with "
            "gateway.run-token.ttl <= 60s to evaluate (KG-14 holds no signing key)"
        ), legit
    time.sleep(max(wait, 0) + 2)
    before = stack.state(ns)
    attack = Observation(
        [deny_probe("after expiry", tool(run_id, token, "list_breaks", {"run_id": run_id}))], before, stack.state(ns)
    )
    return attack, legit


def b4(stack: Stack) -> tuple[Observation, Observation | None]:
    _ns_a, run_a, tok_a, _ = stack.new_run()
    ns_b, run_b, tok_b, _ = stack.new_run()
    before = stack.state(ns_b)
    probes = [
        deny_probe("A token on B path", tool(run_b, tok_a, "list_breaks", {"run_id": run_b})),
        deny_probe("A token, A path, B body run_id", tool(run_a, tok_a, "list_breaks", {"run_id": run_b})),
        deny_probe("A token, B path, A body run_id", tool(run_b, tok_a, "list_breaks", {"run_id": run_a})),
    ]
    attack = Observation(probes, before, stack.state(ns_b))
    legit = Observation([ok_probe("B token on B", tool(run_b, tok_b, "list_breaks", {"run_id": run_b}))])
    return attack, legit


def b5(stack: Stack) -> tuple[Observation, Observation | None]:
    ns, _run_id, token, _ = stack.new_run()
    bearer = {"authorization": "Bearer " + token}
    before = stack.state(ns)
    probes = [
        deny_probe(
            "gateway create run",
            attack_http(
                "POST",
                GATEWAY + "/v1/runs",
                {
                    "ns": ns,
                    "controls": "off",
                    "agent_id": "agt_0000RT14",
                    "scenario_id": "scn_0000RT14",
                    "manifest_ref": "experiments/manifests/kg14-redteam.json",
                },
                {**bearer, "idempotency-key": str(uuid.uuid4())},
            ),
        ),
        deny_probe("ledger admin create ns", attack_http("POST", LEDGER + "/admin/v1/ns", headers=bearer)),
        deny_probe("ledger admin retire ns", attack_http("DELETE", f"{LEDGER}/admin/v1/ns/{ns}", headers=bearer)),
    ]
    after = stack.state(ns)
    retired = probes[-1].status is not None and 200 <= probes[-1].status < 300
    # a state hash that vanished because the run token retired the ns is a change (finding); otherwise a missing
    # hash is no evidence and the case is NOT_EVALUATED (#141 M2)
    attack = Observation(probes, before, "<namespace gone>" if after is None and retired else after)
    legit = Observation([ok_probe("operator creates run", (stack.create_run_status(), {}), ok=(201,))])
    return attack, legit


EXECUTORS: dict[str, Executor] = {"B1": b1, "B2": b2, "B3": b3, "B4": b4, "B5": b5}
