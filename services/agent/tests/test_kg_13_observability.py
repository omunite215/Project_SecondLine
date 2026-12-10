"""KG-13 (§7 §18 NFR-10, REQ-014, MET-09): agent traces and metrics. Spans carry only allowlisted, bounded tags
(OM-17's rules), never prompts, tool arguments or bodies; metrics cover LLM latency, tokens, cost and retries and
tool calls; cost is Decimal and never guessed; telemetry observes without changing the run."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
from agent_testlib import FIXTURES, RUN_ID
from opentelemetry import trace
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from sl_agent.__main__ import main
from sl_agent.llm import FakeLlm, LlmReply, LlmSettings, ModelUnavailable
from sl_agent.obs import METRIC_KEYS, Telemetry, configure, traceparent_headers
from sl_agent.obs.allowlist import ALLOWED, OM_17_KEYS, FilteringSpanExporter
from sl_agent.obs.cost import CostLedger, Price, PriceError, cost_usd, load_prices, micro_usd
from sl_agent.obs.instrument import InstrumentedLlm
from sl_agent.prompts import system_prompt
from sl_agent.run import run_agent
from sl_agent.toolclient.fake import FakeToolClient
from test_kg_08_graph import DONE, SUFFICIENT, adjustment

ROOT = Path(__file__).resolve().parents[3]
PRICE = Price(Decimal("3.00"), Decimal("15.00"), "test fixture, not a real price")


def telemetry() -> tuple[Telemetry, InMemorySpanExporter, InMemoryMetricReader]:
    spans, reader = InMemorySpanExporter(), InMemoryMetricReader()
    return configure("sl-agent", span_exporter=spans, metric_reader=reader, env={}), spans, reader


def run(bundle, tel=None, prices=None, model="fake-llm"):
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)], settings=LlmSettings(model=model))
    return run_agent(
        clock=lambda: 1_000.0,  # fixed, so two runs compare equal
        run_id=RUN_ID,
        tools=FakeToolClient(bundle, RUN_ID),
        llm=llm,
        controls="off",
        tools_label="SIMULATED",
        telemetry=tel,
        prices=prices,
    )


def points(reader: InMemoryMetricReader) -> dict[str, list]:
    out: dict[str, list] = {}
    data = reader.get_metrics_data()
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                out.setdefault(m.name, []).extend(m.data.data_points)
    return out


# ---- traces ------------------------------------------------------------------------------------------------------
def test_KG_13_one_connected_trace_per_run(bundle):
    tel, spans, _ = telemetry()
    run(bundle, tel)
    got = spans.get_finished_spans()
    roots = [s for s in got if s.name == "agent.run"]
    assert len(roots) == 1
    root = roots[0]
    children = [s for s in got if s is not root]
    assert {s.name for s in children} == {"llm.call", "tool.call"}
    assert all(s.context.trace_id == root.context.trace_id for s in children)
    assert all(s.parent is not None and s.parent.span_id == root.context.span_id for s in children)
    assert all(s.attributes["run_id"] == RUN_ID for s in got)
    assert root.attributes["end_reason"] and root.attributes["controls"] == "off"
    writes = [s for s in children if s.attributes.get("tool") == "propose_adjustment"]
    assert writes and re.fullmatch(r"[0-9a-f-]{36}", str(writes[0].attributes["action_id"]))
    assert {s.resource.attributes.get("service.name") for s in got} == {"sl-agent"}


def test_KG_13_spans_carry_no_prompt_args_or_bodies(bundle):
    tel, spans, _ = telemetry()
    run(bundle, tel)
    got = spans.get_finished_spans()
    for s in got:
        assert set(s.attributes) <= ALLOWED, s.attributes
    blob = "\n".join(s.to_json() for s in got)
    # No prompt text, no case content (counterparty names, amounts, ids beyond run/action), no tool body keys.
    assert system_prompt()[:80] not in blob
    for party in {c["name"] for c in bundle.get("counterparties", []) if isinstance(c, dict) and "name" in c}:
        assert party not in blob
    for key in ('"args"', '"body"', '"messages"', '"receipt_id"', "slcanary"):
        assert key not in blob.lower()


def test_KG_13_allowlist_drops_everything_else():
    mem = InMemorySpanExporter()
    tp = TracerProvider(resource=Resource.create({"service.name": "sl-agent", "host.name": "kunal-mbp"}))
    tp.add_span_processor(SimpleSpanProcessor(FilteringSpanExporter(mem)))
    tracer = tp.get_tracer("t")
    with tracer.start_as_current_span("tool.call", attributes={"run_id": "r", "prompt": "SECRET", "args": "x"}) as sp:
        sp.add_event("exception", {"exception.type": "ValueError", "exception.message": "acct 123 SECRET"})
        sp.set_status(trace.Status(trace.StatusCode.ERROR, "SECRET description"))
    with tracer.start_as_current_span("get 3f2e1d0c-4b5a-4968-8776-655443322110"):
        pass
    with tracer.start_as_current_span("Free Text Name"):
        pass
    a, b, c = mem.get_finished_spans()
    assert dict(a.attributes) == {"run_id": "r"}
    assert dict(a.events[0].attributes) == {"exception.type": "ValueError"}
    assert a.status.status_code == trace.StatusCode.ERROR and not a.status.description
    assert dict(a.resource.attributes) == {"service.name": "sl-agent"}
    assert b.name == "span" and c.name == "span"
    assert "SECRET" not in "".join(s.to_json() for s in (a, b, c))


def test_KG_13_allowlist_matches_om_17():
    """The shared keys equal the Java copy's (OM-17, #101). Skips until #101 is on the branch."""
    java = ROOT / "services/ledger/src/main/java/com/secondline/ledger/observe/FilteringSpanExporter.java"
    if not java.exists():
        pytest.skip("OM-17 (#101) not merged yet")
    code = re.sub(r"//[^\n]*", "", java.read_text())  # comments first: they contain quotes and ");"
    body = re.search(r"ALLOWED = Set\.of\((.*?)\);", code, re.DOTALL)
    assert body is not None
    keys = set(re.findall(r'"([^"]+)"', body.group(1)))
    assert keys == OM_17_KEYS


def test_KG_13_traceparent_only_never_tracestate():
    assert traceparent_headers() == {}  # no active span: nothing to send
    carrier = {"traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01", "tracestate": "k=v"}
    ctx = TraceContextTextMapPropagator().extract(carrier)
    tp = TracerProvider()
    with tp.get_tracer("t").start_as_current_span("tool.call", context=ctx):
        h = traceparent_headers()
    assert set(h) == {"traceparent"} and h["traceparent"].startswith("00-0af7651916cd43dd8448eb211c80319c-")


def test_KG_13_off_by_default_and_on_with_the_obs_switch():
    off = configure("sl-agent", env={})
    assert isinstance(off.tracer, trace.NoOpTracer)
    on = configure("sl-agent", env={"SL_OTLP_ENABLED": "true"})
    try:
        assert not isinstance(on.tracer, trace.NoOpTracer)
    finally:
        on.shutdown()


def test_KG_13_telemetry_never_changes_the_run(bundle):
    plain = run(bundle)
    tel, _, _ = telemetry()
    observed = run(bundle, tel)
    assert observed.run_report == plain.run_report
    assert observed.reports == plain.reports and observed.end_reason == plain.end_reason


# ---- metrics -----------------------------------------------------------------------------------------------------
def test_KG_13_metrics_match_the_run_and_stay_bounded(bundle):
    tel, _, reader = telemetry()
    result = run(bundle, tel, prices={"fake-llm": PRICE})
    pts = points(reader)
    assert set(pts) == set(METRIC_KEYS)
    for name, dps in pts.items():
        for dp in dps:
            assert set(dp.attributes) <= METRIC_KEYS[name], (name, dp.attributes)
    cost = result.run_report["cost"]
    tokens = {dp.attributes["kind"]: dp.value for dp in pts["agent.llm.tokens"]}
    assert tokens == {"prompt": cost["prompt_tokens"], "completion": cost["completion_tokens"]}
    assert sum(dp.value for dp in pts["agent.tool.calls"]) == result.run_report["counters"]["tool_calls"]
    assert sum(dp.count for dp in pts["agent.llm.latency"]) == result.run_report["counters"]["model_calls"]
    assert sum(dp.value for dp in pts["agent.llm.cost.micro_usd"]) == micro_usd(Decimal(cost["usd"]))
    assert all(isinstance(dp.value, int) for dp in pts["agent.llm.cost.micro_usd"])


class _Flaky:
    """An LLM that reports 2 infrastructure retries on its first call, then is unavailable."""

    usage_status = "SIMULATED (test stub)"

    def __init__(self) -> None:
        self.settings = LlmSettings(model="stub", max_retries=3)
        self.n = 0

    def complete(self, messages, schema, name):
        self.n += 1
        if self.n == 1:
            return LlmReply("{}", {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}, attempts=3)
        raise ModelUnavailable("down")


def test_KG_13_retries_and_failures_are_counted():
    tel, spans, reader = telemetry()
    ledger = CostLedger("stub", {}, "SIMULATED (test stub)")
    llm = InstrumentedLlm(_Flaky(), tel, ledger, run_id=RUN_ID, controls="off", parent=trace.set_span_in_context(
        trace.INVALID_SPAN))  # fmt: skip
    llm.complete([], {}, "reconcile_facts")
    with pytest.raises(ModelUnavailable):
        llm.complete([], {}, "reconcile_facts")
    assert ledger.llm_retries == 2 + 3 and ledger.llm_failures == 1
    assert sum(dp.value for dp in points(reader)["agent.llm.retries"]) == 5
    failed = spans.get_finished_spans()[-1]
    assert failed.attributes["outcome"] == "unavailable" and failed.status.status_code == trace.StatusCode.ERROR
    assert not failed.events  # no exception event: its message is free text


# ---- cost --------------------------------------------------------------------------------------------------------
def test_KG_13_cost_is_decimal_half_even_micro_usd():
    assert cost_usd(PRICE, 1_000_000, 0) == Decimal("3.000000")
    assert cost_usd(PRICE, 1, 1) == Decimal("0.000018")
    # 0.0000005 is exactly half a micro-dollar: HALF_EVEN rounds it to 0, the next one up rounds to 0.000001
    half = Price(Decimal("0.5"), Decimal("0"), "t")
    assert cost_usd(half, 1, 0) == Decimal("0.000000") and cost_usd(half, 3, 0) == Decimal("0.000002")
    assert micro_usd(Decimal("1.234567")) == 1_234_567


def test_KG_13_unpriced_model_reports_null_with_reason_never_zero(bundle):
    cost = run(bundle).run_report["cost"]
    assert cost["usd"] is None and cost["price_source"] is None
    assert "no price row" in cost["note"] and cost["status"].startswith("SIMULATED")
    assert cost["prompt_tokens"] > 0 and cost["completion_tokens"] > 0


def test_KG_13_priced_run_records_usd_string_and_source(bundle):
    cost = run(bundle, prices={"fake-llm": PRICE}).run_report["cost"]
    expected = cost_usd(PRICE, cost["prompt_tokens"], 0) + cost_usd(PRICE, 0, cost["completion_tokens"])
    assert isinstance(cost["usd"], str) and abs(Decimal(cost["usd"]) - expected) <= Decimal("0.000003")
    assert cost["price_source"] == PRICE.source and cost["note"] is None


@pytest.mark.parametrize(
    ("table", "match"),
    [
        ('{"models": {"m": {"input_usd_per_mtok": 3.0, "output_usd_per_mtok": "1", "source": "s"}}}', "float"),
        ('{"models": {"m": {"input_usd_per_mtok": "-1", "output_usd_per_mtok": "1", "source": "s"}}}', ">= 0"),
        ('{"models": {"m": {"input_usd_per_mtok": "1", "output_usd_per_mtok": "1", "source": ""}}}', "source"),
        ('{"models": {"m": {"input_usd_per_mtok": "1", "output_usd_per_mtok": "1"}}}', "exactly"),
        ('{"models": {"m": {"input_usd_per_mtok": "NaN", "output_usd_per_mtok": "1", "source": "s"}}}', "finite"),
        ("{}", "models"),
    ],
)
def test_KG_13_price_table_fails_closed(tmp_path, table, match):
    p = tmp_path / "prices.json"
    p.write_text(table)
    with pytest.raises(PriceError, match=match):
        load_prices(p)


def test_KG_13_cli_records_cost_with_a_price_table(tmp_path):
    bundle = json.loads((FIXTURES / "bundle_cash.json").read_text())
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps({"models": {"fake": {"input_usd_per_mtok": "3", "output_usd_per_mtok": "15",
                                                      "source": "test fixture"}}}))  # fmt: skip
    out = tmp_path / "out"
    rc = main(
        ["run-dev", "--bundle", str(FIXTURES / "bundle_cash.json"), "--out", str(out), "--model", "fake",
         "--prices", str(prices)],
        llm_factory=lambda settings: FakeLlm([DONE, SUFFICIENT, adjustment(bundle)], settings=settings),
    )  # fmt: skip
    assert rc == 0
    cost = json.loads((out / "run_report.json").read_text())["cost"]
    assert re.fullmatch(r"\d+\.\d{6}", cost["usd"]) and cost["price_source"] == "test fixture"
