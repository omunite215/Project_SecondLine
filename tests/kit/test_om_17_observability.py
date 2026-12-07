"""OM-17 §18 MET-09 MET-10: provisioned Grafana dashboards query only metrics the code emits (or say PLANNED), use the
provisioned datasource uids, and the stack wires OTLP export only when the obs profile runs."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / "infra/observability"
DASHBOARDS = sorted((OBS / "grafana/dashboards").glob("*.json"))
COMPOSE = (ROOT / "infra/compose/docker-compose.yml").read_text()
JAVA = [p for svc in ("gateway", "ledger") for p in (ROOT / f"services/{svc}/src/main/java").rglob("*.java")]

# Prometheus names the collector derives from Micrometer meters: dots → underscores, plus unit / type suffixes.
SUFFIXES = ("_bucket", "_count", "_sum", "_total", "_milliseconds", "_seconds", "_max")
METRIC = re.compile(r"\b((?:gateway|ledger|supervisor)_[a-z_]+)")


def meters_in_code() -> set[str]:
    names = set()
    for p in JAVA:
        for m in re.finditer(r'"((?:gateway|ledger)\.[a-z_.]+)"', p.read_text()):
            names.add(m.group(1).replace(".", "_"))
    return names


def base(metric: str) -> str:
    changed = True
    while changed:
        changed = False
        for s in SUFFIXES:
            if metric.endswith(s):
                metric, changed = metric[: -len(s)], True
    return metric


def datasource_uids() -> set[str]:
    text = (OBS / "grafana/provisioning/datasources/secondline.yaml").read_text()
    return set(re.findall(r"^\s*uid:\s*(\S+)", text, re.M))


class Dashboards(unittest.TestCase):
    def test_OM_17_dashboards_exist_and_parse(self):
        self.assertTrue(DASHBOARDS)
        for p in DASHBOARDS:
            d = json.loads(p.read_text())
            self.assertTrue(d.get("uid"), p.name)
            self.assertFalse(d.get("editable"), f"{p.name}: provisioned dashboards are edited in git, not the UI")
            self.assertTrue(d["panels"], p.name)

    def test_OM_17_panels_use_provisioned_datasources(self):
        uids = datasource_uids()
        self.assertEqual(uids, {"sl-prometheus", "sl-jaeger"})
        for p in DASHBOARDS:
            for panel in json.loads(p.read_text())["panels"]:
                self.assertIn(panel["datasource"]["uid"], uids, panel["title"])
                for t in panel.get("targets", []):
                    self.assertIn(t["datasource"]["uid"], uids, panel["title"])

    def test_OM_17_every_metric_is_emitted_by_code_or_marked_planned(self):
        emitted = meters_in_code()
        self.assertTrue({"gateway_onpath", "gateway_decisions", "ledger_approvals_pending", "ledger_runs_halted",
                         "ledger_outbox_backlog"} <= emitted, emitted)
        for p in DASHBOARDS:
            for panel in json.loads(p.read_text())["panels"]:
                planned = "PLANNED" in panel["title"] or "PLANNED" in panel.get("description", "")
                for t in panel.get("targets", []):
                    for m in METRIC.findall(t["expr"]):
                        if base(m) not in emitted:
                            self.assertTrue(planned, f"{panel['title']}: {m} is not emitted by gateway/ledger code")

    def test_OM_17_card_panels_present(self):
        exprs = " ".join(t["expr"] for p in DASHBOARDS for panel in json.loads(p.read_text())["panels"]
                         for t in panel.get("targets", []))
        for needed in ("gateway_onpath_milliseconds_bucket", 'decision="DENY"', "controls", "ledger_approvals_pending",
                       "ledger_outbox_backlog", "ledger_outbox_oldest_unpublished_age_seconds", "ledger_runs_halted",
                       "supervisor_consumer_lag", "supervisor_detection_delay"):
            self.assertIn(needed, exprs)
        for q in ("0.5", "0.95", "0.99"):
            self.assertIn(f"histogram_quantile({q}", exprs)


class Wiring(unittest.TestCase):
    def test_OM_17_grafana_mounts_provisioning_read_only(self):
        self.assertIn("../observability/grafana/provisioning:/etc/grafana/provisioning:ro", COMPOSE)
        self.assertIn("../observability/grafana/dashboards:/var/lib/grafana/dashboards:ro", COMPOSE)
        provider = (OBS / "grafana/provisioning/dashboards/secondline.yaml").read_text()
        self.assertIn("path: /var/lib/grafana/dashboards", provider)
        self.assertIn("allowUiUpdates: false", provider)

    def test_OM_17_services_export_otlp_only_when_obs_runs(self):
        self.assertEqual(COMPOSE.count("SL_OTLP_ENABLED: ${SL_OTLP_ENABLED:-false}"), 2)  # ledger + gateway, off by default
        self.assertEqual(COMPOSE.count("SL_OTLP_TRACES_URL: http://otel-collector:4318/v1/traces"), 2)
        make = (ROOT / "Makefile").read_text()
        self.assertIn("SL_OTLP_ENABLED=$(if $(filter obs,$(PROFILES)),true,false)", make)
        for svc in ("gateway", "ledger"):
            yml = (ROOT / f"services/{svc}/src/main/resources/application.yml").read_text()
            self.assertIn("enabled: ${SL_OTLP_ENABLED:false}", yml, svc)

    def test_OM_17_no_java_agent_bypasses_the_span_allowlist(self):
        # OM-15 audit note 1: exporters only as Spring beans; a -javaagent ships its own SDK and exporter.
        self.assertNotIn("javaagent", COMPOSE)
        for svc in ("gateway", "ledger"):
            self.assertNotIn("javaagent", (ROOT / f"services/{svc}/Dockerfile").read_text())
            for p in (ROOT / f"services/{svc}/src/main/java").rglob("*.java"):
                text = p.read_text()
                self.assertNotIn("SdkTracerProvider.builder", text, p)
                self.assertNotIn("BatchSpanProcessor.builder", text, p)

    def test_OM_17_collector_pipelines(self):
        cfg = (OBS / "otel-collector.yaml").read_text()
        self.assertIn("traces: {receivers: [otlp], exporters: [otlp/jaeger]}", cfg)
        self.assertIn("metrics: {receivers: [otlp], exporters: [prometheus]}", cfg)
        self.assertIn("otel-collector:8889", (OBS / "prometheus.yml").read_text())


if __name__ == "__main__":
    unittest.main()
