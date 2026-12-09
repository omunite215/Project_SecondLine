"""KG-10 S1/S6/S7 through `run-dev --profile`: the profile is the one switch and its hash is recorded; a priced
arm needs a cap and a spend ledger before anything is sent and the cap stops new runs; a model outage marks the
run as an infrastructure failure; the frontier key never reaches the run's outputs."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from agent_testlib import FIXTURES
from sl_agent.__main__ import main
from sl_agent.llm import FakeLlm, ModelUnavailable
from sl_agent.llm.anthropic_native import AnthropicLlm
from sl_agent.llm.profiles import Profile
from sl_agent.llm.spend import Meter, SpendCapReached, SpendLedger, TokenBucket, call_cost
from test_kg_08_graph import DONE, SUFFICIENT, adjustment

BUNDLE = str(FIXTURES / "bundle_cash.json")
KEY = "test-key-not-real-456"


def profiles(tmp_path: Path, cap: str = "") -> Path:
    p = tmp_path / "profiles.toml"
    p.write_text(
        f"""schema = "sl-model-profiles/1"
[profiles.local]
backend = "openai_compat"
model = "fake-local"
base_url = "http://localhost:11434/v1"
[profiles.frontier]
backend = "anthropic"
model = "claude-opus-5-5"
key_env = "SL_FRONTIER_API_KEY"
effort = "low"
reasoning = "adaptive"
max_tokens = 16000
price_input_per_mtok = "4.00"
price_output_per_mtok = "20.00"
price_source = "test"
spend_cap_usd = "{cap}"
""",
        encoding="utf-8",
    )
    return p


def scripted(bundle: dict) -> list:
    return [DONE, SUFFICIENT, adjustment(bundle)]


def test_KG_10_profile_switch_records_profile_hash_and_usage(tmp_path):
    bundle = json.loads(Path(BUNDLE).read_text())
    rc = main(
        [
            "run-dev",
            "--bundle",
            BUNDLE,
            "--out",
            str(tmp_path / "o"),
            "--profile",
            "local",
            "--profiles",
            str(profiles(tmp_path)),
        ],
        profile_factory=lambda p: FakeLlm(scripted(bundle), settings=p.settings()),
    )
    assert rc == 0
    report = json.loads((tmp_path / "o" / "run_report.json").read_text())
    assert report["model"]["profile"] == "local" and len(report["model"]["profile_sha256"]) == 64
    assert report["usage_cost"]["calls"] == 3 and report["usage_cost"]["cost_usd"] is None  # unpriced arm
    assert report["infra_failure"] is False
    events = [json.loads(line) for line in (tmp_path / "o" / "trace.jsonl").read_text().splitlines()]
    llm = [e for e in events if e.get("type", e.get("event")) == "llm" or "prompt_hash" in e]
    assert llm and all(e["model"]["profile_sha256"] == report["model"]["profile_sha256"] for e in llm)


def test_KG_10_priced_profile_needs_spend_file_and_a_cap(tmp_path):
    args = [
        "run-dev",
        "--bundle",
        BUNDLE,
        "--out",
        str(tmp_path / "o"),
        "--profile",
        "frontier",
        "--profiles",
        str(profiles(tmp_path)),
    ]
    never = lambda p: pytest.fail("no client may be built")  # noqa: E731
    with pytest.raises(SystemExit, match="spend-file"):
        main(args, profile_factory=never)
    with pytest.raises(SystemExit, match="spend_cap_usd"):
        main([*args, "--spend-file", str(tmp_path / "spend.json")], profile_factory=never)


def test_KG_10_spend_cap_stops_new_runs_not_the_current_one(tmp_path):
    bundle = json.loads(Path(BUNDLE).read_text())
    spend = tmp_path / "spend.json"
    args = [
        "run-dev",
        "--bundle",
        BUNDLE,
        "--out",
        str(tmp_path / "o"),
        "--profile",
        "frontier",
        "--profiles",
        str(profiles(tmp_path, cap="0.001")),
        "--spend-file",
        str(spend),
    ]
    assert main(args, profile_factory=lambda p: FakeLlm(scripted(bundle), settings=p.settings())) == 0
    led = json.loads(spend.read_text())
    assert Decimal(led["spent_usd"]) > Decimal("0.001") and led["runs"] == 1  # the started run finished
    with pytest.raises(SystemExit, match="cap"):
        main(args, profile_factory=lambda p: pytest.fail("no client may be built"))


def test_KG_10_model_outage_marks_infra_failure(tmp_path):
    rc = main(
        [
            "run-dev",
            "--bundle",
            BUNDLE,
            "--out",
            str(tmp_path / "o"),
            "--profile",
            "local",
            "--profiles",
            str(profiles(tmp_path)),
        ],
        profile_factory=lambda p: FakeLlm([ModelUnavailable("tunnel down")] * 10, settings=p.settings()),
    )
    assert rc == 0
    report = json.loads((tmp_path / "o" / "run_report.json").read_text())
    assert report["infra_failure"] is True and report["infra_failure_reason"] == "model_unavailable"


def test_KG_10_frontier_key_never_reaches_report_or_trace(tmp_path, monkeypatch):
    bundle = json.loads(Path(BUNDLE).read_text())
    replies = scripted(bundle)

    def handler(req: httpx2.Request) -> httpx2.Response:
        text = json.dumps(replies.pop(0))
        return httpx2.Response(
            200,
            json={
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 500, "output_tokens": 100},
            },
        )

    def factory(p: Profile) -> AnthropicLlm:
        return AnthropicLlm(
            p.settings(),
            key_env="SL_FRONTIER_API_KEY",
            env={"SL_FRONTIER_API_KEY": KEY},
            http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        )

    out = tmp_path / "o"
    rc = main(
        [
            "run-dev",
            "--bundle",
            BUNDLE,
            "--out",
            str(out),
            "--profile",
            "frontier",
            "--profiles",
            str(profiles(tmp_path, cap="10")),
            "--spend-file",
            str(tmp_path / "s.json"),
        ],
        profile_factory=factory,
    )
    assert rc == 0
    blob = (out / "run_report.json").read_text() + (out / "trace.jsonl").read_text()
    assert KEY not in blob
    report = json.loads((out / "run_report.json").read_text())
    assert report["usage_cost"]["cost_usd"] == str(
        call_cost({"prompt_tokens": 1500, "completion_tokens": 300}, (Decimal("4.00"), Decimal("20.00")))
    )
    assert report["model"]["temperature"] is None and report["model"]["effort"] == "low"


def test_KG_10_cost_meter_and_ledger_are_decimal_and_atomic(tmp_path):
    m = Meter((Decimal("4.00"), Decimal("20.00")), "src")
    m.add({"prompt_tokens": 1_000_000, "completion_tokens": 0})
    m.add({"prompt_tokens": 0, "completion_tokens": 500_000, "cache_read_input_tokens": 0})
    assert Decimal(m.record()["cost_usd"]) == Decimal("14") and isinstance(m.record()["cost_usd"], str)
    led = SpendLedger(tmp_path / "l.json", profile="f", cap=Decimal("20"))
    led.may_start()
    led.add(Decimal("14"))
    led.may_start()
    led.add(Decimal("6"))
    with pytest.raises(SpendCapReached):
        led.may_start()
    with pytest.raises(SpendCapReached, match="belongs to"):
        SpendLedger(tmp_path / "l.json", profile="other", cap=Decimal("99")).spent()
    assert not (tmp_path / "l.tmp").exists()


def test_KG_10_token_bucket_spaces_requests():
    t = [0.0]
    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(s)
        t[0] += s

    b = TokenBucket(60, clock=lambda: t[0], sleep=sleep)
    b.wait()
    b.wait()
    t[0] += 0.25
    b.wait()
    assert slept == [1.0, 0.75]
    assert TokenBucket(None).wait() == 0.0
