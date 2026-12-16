"""ADR-014 Addendum G (OM-38) + OM-35 step 4 (KG-11): the supervisor signs its service token with library Ed25519 from
its mounted JWK, fails closed without a usable key, and posts a contract-valid I9 heartbeat that says `live` only
while I9 really runs."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from sl_supervisor.halt_http import (
    AUDIENCE,
    LEDGER_AUDIENCE,
    HaltUnavailable,
    HttpHaltSink,
    JwkSigner,
    UnavailableSigner,
    load_signer,
)
from sl_supervisor.heartbeat import GROUP, HeartbeatPoster, I9Mode, heartbeat_body, run_heartbeat

REPO = Path(__file__).resolve().parents[3]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@pytest.fixture
def key(tmp_path: Path) -> tuple[Path, Ed25519PrivateKey]:
    k = Ed25519PrivateKey.generate()
    d = k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    x = k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    p = tmp_path / "supervisor-service.jwk"
    p.write_text(json.dumps({"kty": "OKP", "crv": "Ed25519", "kid": "sup-test01", "d": _b64(d), "x": _b64(x)}))
    return p, k


@pytest.mark.parametrize("aud", [AUDIENCE, LEDGER_AUDIENCE])
def test_KG_11_S7_ADR_014_G_jwk_signer_token_verifies_against_the_public_key(key: Any, aud: str) -> None:
    path, k = key
    tok = JwkSigner(path, clock=lambda: 1_800_000_000).token(aud)
    h, c, sig = tok.split(".")
    k.public_key().verify(_unb64(sig), f"{h}.{c}".encode())  # raises on a bad signature
    header, claims = json.loads(_unb64(h)), json.loads(_unb64(c))
    assert header == {"alg": "EdDSA", "typ": "sl-svc+jwt", "kid": "sup-test01"}
    assert claims["aud"] == [aud] and claims["iss"] == "secondline-supervisor" and claims["sub"] == "supervisor"
    assert claims["exp"] - claims["iat"] == 60


@pytest.mark.parametrize("content", [None, "not json", json.dumps({"kty": "OKP", "crv": "Ed25519", "kid": "k"})])
def test_KG_11_S7_ADR_014_G_no_usable_key_fails_closed(tmp_path: Path, content: str | None) -> None:
    """Missing file, garbage, or a public-only JWK → UnavailableSigner → the halt is HALT_UNAVAILABLE, nothing sent."""
    path = tmp_path / "k.jwk"
    if content is not None:
        path.write_text(content)
    signer = load_signer(str(path))
    assert isinstance(signer, UnavailableSigner)
    sent: list[Any] = []
    sink = HttpHaltSink("http://gw.test", signer, transport=lambda *a: sent.append(a) or 200)
    with pytest.raises(HaltUnavailable):
        sink.halt("6f1e1f4e-0000-4000-8000-000000000001", "6f1e1f4e-0000-4000-8000-000000000002", "I9 suspense")
    assert sent == [] and isinstance(load_signer(None), UnavailableSigner)


def test_KG_11_OM_35_heartbeat_body_is_on_contract() -> None:
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    contracts = REPO / "packages" / "contracts"
    common = json.loads((contracts / "common.schema.json").read_text())
    schema = json.loads((contracts / "runs" / "supervisor_heartbeat.schema.json").read_text())
    v = Draft202012Validator(schema, registry=Registry().with_resource(common["$id"], Resource.from_contents(common)))
    t = datetime(2026, 12, 16, 9, 0, 0, 123456, tzinfo=UTC)
    for mode in ("live", "not_evaluated"):
        body = heartbeat_body(mode, t, t)
        assert [e.message for e in v.iter_errors(body)] == [] and body["consumer_group"] == GROUP


def test_KG_11_OM_35_i9_mode_is_live_only_while_i9_really_runs() -> None:
    m = I9Mode()
    assert m.next(True, 0) == "live"
    assert m.next(True, 0) == "live"
    assert m.next(True, 1) == "not_evaluated"  # a mutation went unchecked since the last beat
    assert m.next(True, 1) == "live"
    assert m.next(False, 1) == "not_evaluated"  # no reader (no signer / no URL)


def test_KG_11_OM_35_heartbeat_posts_with_the_ledger_token_and_never_raises(key: Any) -> None:
    path, _ = key
    calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> int:
        calls.append((url, json.loads(body), headers))
        return 204

    poster = HeartbeatPoster("http://ledger.test/", JwkSigner(path), transport=transport)
    t = datetime.now(UTC)
    assert poster.send(heartbeat_body("live", t, t)) == 204
    url, body, headers = calls[0]
    assert url == "http://ledger.test/supervisor/v1/heartbeat" and body["i9_mode"] == "live"
    claims = json.loads(_unb64(headers["Authorization"].removeprefix("Bearer ").split(".")[1]))
    assert claims["aud"] == [LEDGER_AUDIENCE]

    def broken(*_a: Any) -> int:
        raise OSError("down")

    logs: list[dict[str, Any]] = []
    assert HeartbeatPoster("http://l", JwkSigner(path), transport=broken, log=logs.append).send(body) == 0
    assert logs == [{"event": "heartbeat_not_sent", "reason": "OSError"}]
    assert HeartbeatPoster("http://l", UnavailableSigner(), transport=transport).send(body) == 0


def test_KG_11_OM_35_heartbeat_loop_beats_until_stopped(key: Any) -> None:
    path, _ = key
    sent: list[dict[str, Any]] = []
    poster = HeartbeatPoster(
        "http://l", JwkSigner(path), transport=lambda u, b, h, t: sent.append(json.loads(b)) or 204
    )

    async def go() -> int:
        stop = asyncio.Event()
        task = asyncio.create_task(run_heartbeat(poster, lambda: "live", stop, datetime.now(UTC), interval_s=0.01))
        await asyncio.sleep(0.05)
        stop.set()
        return await task

    n = asyncio.run(go())
    assert n >= 2 and len(sent) == n and all(b["i9_mode"] == "live" for b in sent)


def _answer(status: int, message: str) -> Any:
    body = json.dumps({"error_code": "PERMISSION_DENIED", "message": message}).encode()
    return lambda *a: (status, body)


def test_KG_11_S7_a_halt_for_an_ended_run_is_not_applicable_not_fatal(key: Any) -> None:
    """KG-18 campaign 2026-12-16: the supervisor asked to halt a 3-second rules-arm run whose namespace was already
    retired. The gateway answered 403 "unknown run", the sink raised HaltUnavailable and the service stopped, so every
    monitor/full write was refused. A 403 whose message isn't the token refusal now means "nothing left to halt"."""
    path, _ = key
    sink = HttpHaltSink("http://gw.test", JwkSigner(path), transport=_answer(403, "unknown run"))
    ns, run = "6f1e1f4e-0000-4000-8000-000000000001", "6f1e1f4e-0000-4000-8000-000000000002"
    sink.halt(ns, run, "I9 suspense")  # no raise
    assert sink.not_applicable == [(ns, run, "unknown run")] and sink.sent == []


@pytest.mark.parametrize(
    "answer",
    [_answer(403, "supervisor token required"), lambda *a: (403, b"not json"), lambda *a: 403, _answer(500, "x")],
)
def test_KG_11_S7_a_refused_token_or_unreadable_answer_still_stops(key: Any, answer: Any) -> None:
    path, _ = key
    sink = HttpHaltSink("http://gw.test", JwkSigner(path), transport=answer)
    with pytest.raises(HaltUnavailable):
        sink.halt("6f1e1f4e-0000-4000-8000-000000000001", "6f1e1f4e-0000-4000-8000-000000000002", "I9 suspense")
