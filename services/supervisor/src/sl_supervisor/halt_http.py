"""KG-11 S7: the HTTP halt sink. `POST {gateway}/internal/v1/ns/{ns}/runs/{run_id}:halt` (OM-12, ADR-014 Addendum B)
with body `{"reason": "INVARIANT_VIOLATION", "invariant": "I<n>"}` (runs/halt_request.schema.json) and the
supervisor's own service token: an `sl-svc+jwt` EdDSA JWT, iss `secondline-supervisor`, sub `supervisor`,
aud `gateway-internal`, at most 5 minutes (the gateway's SupervisorTokens checks each of these).

Signing is behind `TokenSigner`. No Ed25519 signing is hand-written here: `JwkSigner` uses `cryptography` (pinned
under ADR-014 Addendum G). Without a usable key, `UnavailableSigner` raises SignerUnavailable and the sink raises
HaltUnavailable. The Kafka
adapter turns that into an alert + `HALT_UNAVAILABLE` incident and stops without committing the offset, so the
ledger's watch sees no live supervisor and monitor/full runs are excluded as `supervisor_gap` — fail closed, never a
silently skipped halt.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

ISSUER = "secondline-supervisor"
SUBJECT = "supervisor"
AUDIENCE = "gateway-internal"  # the halt route
LEDGER_AUDIENCE = "ledger-supervisor"  # OM-34 posted-lines route (#175)
AUDIENCES = (AUDIENCE, LEDGER_AUDIENCE)  # one key, two audiences
TOKEN_TYPE = "sl-svc+jwt"  # noqa: S105 (JWT typ header value, not a secret)
MAX_LIFETIME_S = 300
_INVARIANT = re.compile(r"^(I(?:[1-9]|1[0-9]))\b")


class SignerUnavailable(RuntimeError):
    """No approved signing library yet (14-day release rule)."""


class HaltUnavailable(RuntimeError):
    """A halt was due but could not be sent (no signer, transport failure or a non-2xx answer)."""


class TokenSigner(Protocol):
    def token(self, audience: str) -> str:
        """A compact JWS for one of AUDIENCES (the same supervisor key signs both)."""
        ...


def token_header(kid: str) -> dict[str, str]:
    return {"alg": "EdDSA", "typ": TOKEN_TYPE, "kid": kid}


def token_claims(now_s: int, audience: str, lifetime_s: int = 60) -> dict[str, Any]:
    if audience not in AUDIENCES:
        raise ValueError(f"audience must be one of {AUDIENCES}")
    if not 0 < lifetime_s <= MAX_LIFETIME_S:
        raise ValueError(f"token lifetime must be in (0, {MAX_LIFETIME_S}] s")
    return {"iss": ISSUER, "sub": SUBJECT, "aud": [audience], "iat": now_s, "nbf": now_s, "exp": now_s + lifetime_s}


@dataclass(frozen=True)
class UnavailableSigner:
    detail: str = (
        "no approved Ed25519 signing library yet: cryptography 51.0.1 (in uv.lock) passes the 14-day rule on "
        "2026-12-18; pin it as a supervisor dependency then and wire a JwkSigner"
    )

    def token(self, audience: str) -> str:
        raise SignerUnavailable(self.detail)


def _b64url(raw: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    import base64

    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass
class JwkSigner:
    """ADR-014 Addendum G (OM-38): the supervisor's Ed25519 service token from its mounted private JWK
    (`SL_SUPERVISOR_JWK_PATH`). Library Ed25519 only (`cryptography`, pinned 51.0.1 = the uv.lock version); nothing
    hand-written. A compact JWS: header {alg EdDSA, typ sl-svc+jwt, kid}, the KG-11 claims (`token_claims`)."""

    path: Path
    clock: Callable[[], int] = field(default=lambda: int(time.time()))
    lifetime_s: int = 60

    def __post_init__(self) -> None:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        jwk = json.loads(Path(self.path).read_text(encoding="utf-8"))
        if jwk.get("kty") != "OKP" or jwk.get("crv") != "Ed25519" or not jwk.get("d") or not jwk.get("kid"):
            raise ValueError("the supervisor JWK must be a private Ed25519 OKP key with a kid")
        self.kid = str(jwk["kid"])
        self._key = Ed25519PrivateKey.from_private_bytes(_b64url_decode(str(jwk["d"])))

    def token(self, audience: str) -> str:
        header = _b64url(json.dumps(token_header(self.kid), separators=(",", ":")).encode())
        claims = _b64url(
            json.dumps(token_claims(self.clock(), audience, self.lifetime_s), separators=(",", ":")).encode()
        )
        signing_input = f"{header}.{claims}".encode("ascii")
        return f"{header}.{claims}.{_b64url(self._key.sign(signing_input))}"


def load_signer(jwk_path: str | None) -> TokenSigner:
    """JwkSigner when the mounted key loads; otherwise UnavailableSigner (halts fail closed: HALT_UNAVAILABLE, and I9
    stays NOT_EVALUATED). The key's content is never logged."""
    if not jwk_path:
        return UnavailableSigner("SL_SUPERVISOR_JWK_PATH is not set")
    try:
        return JwkSigner(Path(jwk_path))
    except Exception as e:  # missing / unreadable / not an Ed25519 private JWK
        return UnavailableSigner(f"supervisor signing key unusable ({type(e).__name__})")


def halt_body(reason: str) -> dict[str, str]:
    """The Supervisor passes '<invariant>: <detail>'; the wire body carries only the enum and the invariant id."""
    m = _INVARIANT.match(reason)
    if not m:
        raise ValueError(f"halt reason must start with an invariant id I1..I19, got {reason[:40]!r}")
    return {"reason": "INVARIANT_VIOLATION", "invariant": m.group(1)}


Transport = Callable[[str, bytes, dict[str, str], float], "int | tuple[int, bytes]"]
TOKEN_REFUSED_MESSAGE = "supervisor token required"  # gateway HaltController: the only 403 that means "our token"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect (review #183 must-fix 2): urllib would replay the halt as a GET to the new location with
    the bearer still attached, and a 200 there would record a halt that never happened. The 3xx surfaces as an
    HTTPError, which the sink treats as unavailable; the gateway's LedgerClient treats redirects the same way."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _urllib_post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310 (fixed http(s) URL)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read(4096)
    except urllib.error.HTTPError as e:
        try:
            return int(e.code), e.read(4096)
        except OSError:
            return int(e.code), b""


def _message(raw: bytes) -> str | None:
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    msg = doc.get("message") if isinstance(doc, dict) else None
    return msg if isinstance(msg, str) else None


def _canonical_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except (ValueError, AttributeError, TypeError):
        return False


@dataclass
class HttpHaltSink:
    gateway_url: str
    signer: TokenSigner
    transport: Transport = _urllib_post
    timeout_s: float = 5.0
    sent: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    not_applicable: list[tuple[str, str, str]] = field(default_factory=list)  # (ns, run_id, gateway message)

    def __post_init__(self) -> None:
        if not self.gateway_url.startswith(("http://", "https://")):
            raise ValueError("gateway_url must be http(s)")
        self.gateway_url = self.gateway_url.rstrip("/")

    def halt(self, ns: str, run_id: str, reason: str) -> None:
        if not (_canonical_uuid(ns) and _canonical_uuid(run_id)):  # never build a URL from a non-canonical id
            raise HaltUnavailable("halt not sent: ns and run_id must be canonical UUIDs")
        body = halt_body(reason)
        try:
            token = self.signer.token(AUDIENCE)
        except SignerUnavailable as e:
            raise HaltUnavailable(f"halt for run {run_id} not sent: {e}") from e
        url = f"{self.gateway_url}/internal/v1/ns/{ns}/runs/{run_id}:halt"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        try:
            answer = self.transport(url, json.dumps(body).encode(), headers, self.timeout_s)
        except OSError as e:
            raise HaltUnavailable(f"halt for run {run_id} not sent: {type(e).__name__}") from e
        status, raw = answer if isinstance(answer, tuple) else (answer, b"")
        if status == 403:
            # KG-18 campaign 2026-12-16: a run that already ended (its namespace retired) is "unknown run" to the
            # gateway. There is nothing left to halt, so this is recorded, not fatal. Only the token refusal (or an
            # unreadable answer) still means the halt path is broken and stops the service fail-closed.
            msg = _message(raw)
            if msg is not None and msg != TOKEN_REFUSED_MESSAGE:
                self.not_applicable.append((ns, run_id, msg[:200]))
                return
        if not 200 <= status < 300:
            raise HaltUnavailable(f"halt for run {run_id} answered HTTP {status}")
        self.sent.append((ns, run_id, body))


def now_s() -> int:
    return int(time.time())
