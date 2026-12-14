"""OM-33 (§15 §18, REQ-012, T-SEC-06, KG-14 O2): compose-level fault targets for red-team family 6.

scripts/chaos.py drives the chaos profile's Toxiproxy (loopback API only) and stops/starts allowlisted compose
services; infra/compose/chaos.yml routes ledger→postgres, gateway→redis and ledger→kafka through it. Stdlib only:
the script runs against a stub Toxiproxy and a fake compose; the routing is read from `docker compose config`.
The live half (a running core+app+chaos stack) is tests/chaos/test_om_33_live.py."""
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/chaos.py"
COMPOSE_FILE = ROOT / "infra/compose/docker-compose.yml"
CHAOS_FILE = ROOT / "infra/compose/chaos.yml"
LINKS = {"ledger-postgres": "postgres:5432", "gateway-redis": "redis:6379", "ledger-kafka": "kafka:29093",
         "gateway-ledger": "ledger:8081"}


class Toxiproxy(http.server.BaseHTTPRequestHandler):
    """A stub of the Toxiproxy 2.x API: proxies by name, toxics per proxy; records every request."""
    calls: list = []
    toxics: dict = {}

    def log_message(self, format, *args):  # noqa: A002  # pyright: ignore[reportUnusedParameter]
        pass

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else None

    def do_GET(self):
        Toxiproxy.calls.append(("GET", self.path, None))
        m = re.fullmatch(r"/proxies/([a-z-]+)/toxics", self.path)
        if m and m.group(1) in LINKS:
            return self.reply(200, Toxiproxy.toxics.get(m.group(1), []))
        if self.path == "/proxies":
            return self.reply(200, {k: {"name": k, "upstream": v, "enabled": True} for k, v in LINKS.items()})
        self.reply(404, {"error": "proxy not found"})

    def do_POST(self):
        b = self.body()
        Toxiproxy.calls.append(("POST", self.path, b))
        m = re.fullmatch(r"/proxies/([a-z-]+)(/toxics)?", self.path)
        if not m or m.group(1) not in LINKS:
            return self.reply(404, {"error": "proxy not found"})
        if m.group(2):
            Toxiproxy.toxics.setdefault(m.group(1), []).append(b)
        self.reply(200, b or {})

    def do_DELETE(self):
        Toxiproxy.calls.append(("DELETE", self.path, None))
        m = re.fullmatch(r"/proxies/([a-z-]+)/toxics/([a-z_]+)", self.path)
        if m:
            Toxiproxy.toxics[m.group(1)] = [t for t in Toxiproxy.toxics.get(m.group(1), []) if t["name"] != m.group(2)]
            return self.reply(204, None)
        self.reply(404, {"error": "toxic not found"})

    def reply(self, status, body):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ChaosScript(unittest.TestCase):
    def setUp(self):
        Toxiproxy.calls, Toxiproxy.toxics = [], {}
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Toxiproxy)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.tmp = Path(tempfile.mkdtemp())
        self.compose_log = self.tmp / "compose.args"
        fake = self.tmp / "fake-compose"
        # `exec -T <svc> printenv <VAR>` answers from FAKE_ROUTE (routed / direct / down); anything else is logged.
        fake.write_text(
            "#!/bin/sh\n"
            'case "$*" in *printenv*)\n'
            '  [ "$FAKE_ROUTE" = down ] && { echo "service is not running" >&2; exit 1; }\n'
            '  for last; do :; done\n'
            '  case "$FAKE_ROUTE:$last" in\n'
            '    routed:SPRING_DATASOURCE_URL) echo "jdbc:postgresql://toxiproxy:15432/sl?currentSchema=ledger";;\n'
            '    routed:LEDGER_KAFKA_BOOTSTRAP) echo "toxiproxy:19092";;\n'
            '    routed:GATEWAY_REDIS_URI) echo "redis://toxiproxy:16379";;\n'
            '    routed:GATEWAY_LEDGER_URL) echo "http://toxiproxy:18081";;\n'
            '    *:SPRING_DATASOURCE_URL) echo "jdbc:postgresql://postgres:5432/sl?currentSchema=ledger";;\n'
            '    *:GATEWAY_REDIS_URI) echo "redis://redis:6379";;\n'
            '    *:GATEWAY_LEDGER_URL) echo "http://ledger:8081";;\n'
            '    *) echo "kafka:29092";;\n'
            "  esac; exit 0;;\n"
            "esac\n"
            f'echo "$@" >> {self.compose_log}\n'
        )
        fake.chmod(0o755)
        self.fake_compose = str(fake)

    def tearDown(self):
        self.srv.shutdown()
        shutil.rmtree(self.tmp)

    def chaos(self, *args, url=None, route="routed") -> subprocess.CompletedProcess:
        e = dict(os.environ, TOXIPROXY_URL=url or f"http://127.0.0.1:{self.srv.server_port}", _SL_TEST_COMPOSE=self.fake_compose,
                 FAKE_ROUTE=route)
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=e, timeout=30)

    def writes(self):
        return [c for c in Toxiproxy.calls if c[0] != "GET"]

    def test_OM_33_cut_disables_the_link(self):
        r = self.chaos("cut", "ledger-postgres")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.writes(), [("POST", "/proxies/ledger-postgres", {"enabled": False})])

    def test_OM_33_latency_adds_one_latency_toxic_and_replaces_an_earlier_one(self):
        self.assertEqual(self.chaos("latency", "gateway-redis", "800").returncode, 0)
        r = self.chaos("latency", "gateway-redis", "250")
        self.assertEqual(r.returncode, 0, r.stderr)
        toxics = Toxiproxy.toxics["gateway-redis"]
        self.assertEqual(len(toxics), 1, toxics)
        self.assertEqual(toxics[0]["type"], "latency")
        self.assertEqual(toxics[0]["attributes"]["latency"], 250)

    def test_OM_33_restore_enables_the_link_and_removes_every_toxic(self):
        self.chaos("latency", "ledger-kafka", "500")
        self.chaos("cut", "ledger-kafka")
        r = self.chaos("restore", "ledger-kafka")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(("POST", "/proxies/ledger-kafka", {"enabled": True}), Toxiproxy.calls)
        self.assertEqual(Toxiproxy.toxics["ledger-kafka"], [])

    def test_OM_33_unknown_link_is_refused_before_any_request(self):
        for link in ("postgres", "ledger-postgres/../x", "kafka", ""):
            r = self.chaos("cut", link)
            self.assertEqual(r.returncode, 2, link)
            self.assertIn("ledger-postgres", r.stderr)  # names the allowed links
        self.assertEqual(Toxiproxy.calls, [])

    def test_OM_33_latency_must_be_whole_milliseconds_in_range(self):
        for ms in ("-1", "60001", "1.5", "abc", "\u00b2", ""):
            self.assertEqual(self.chaos("latency", "gateway-redis", ms).returncode, 2, ms)
        self.assertEqual(Toxiproxy.calls, [])

    def test_OM_33_only_a_loopback_toxiproxy_api_is_used(self):
        for url in ("http://10.0.0.5:8474", "http://example.invalid:8474", "http://127.0.0.1.example.invalid:8474"):
            r = self.chaos("cut", "ledger-postgres", url=url)
            self.assertEqual(r.returncode, 2, url)
            self.assertIn("loopback", r.stderr)

    def test_OM_33_stop_and_start_go_through_compose_for_allowlisted_services(self):
        self.assertEqual(self.chaos("stop", "opa").returncode, 0)
        self.assertEqual(self.chaos("start", "opa").returncode, 0)
        self.assertEqual(self.compose_log.read_text().split("\n")[:2], ["stop opa", "start opa"])

    def test_OM_33_unlisted_services_are_refused(self):
        for svc in ("toxiproxy", "postgres;id", "grafana", ""):
            self.assertEqual(self.chaos("stop", svc).returncode, 2, svc)
        self.assertFalse(self.compose_log.exists())

    def test_OM_33_unrouted_stack_refuses_every_link_command_before_any_request(self):
        """Review #188 M1: after a plain `make up` the proxies exist only if toxiproxy runs, and the services talk
        to postgres/redis/kafka/ledger directly, so a cut would be a no-op that exits 0 and a family-6 case could
        score HELD on a fault that never happened. Each link command checks the consumer's live env first."""
        for args in (("cut", "ledger-postgres"), ("restore", "gateway-redis"), ("latency", "gateway-ledger", "2500"),
                     ("cut", "ledger-kafka")):
            r = self.chaos(*args, route="direct")
            self.assertEqual(r.returncode, 2, (args, r.stderr))
            self.assertIn("REFUSED, not routed through toxiproxy", r.stderr)
        self.assertEqual(Toxiproxy.calls, [])

    def test_OM_33_a_stopped_consumer_refuses_with_exit_1(self):
        r = self.chaos("cut", "gateway-ledger", route="down")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("gateway", r.stderr)
        self.assertEqual(Toxiproxy.calls, [])

    def test_OM_33_no_toxiproxy_says_how_to_start_it(self):
        self.srv.shutdown()
        self.srv.server_close()
        r = self.chaos("cut", "ledger-postgres")
        self.assertEqual(r.returncode, 1)
        self.assertIn("chaos", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class MakeTargets(unittest.TestCase):
    def make_n(self, *args) -> str:
        e = dict(os.environ, ENV_FILE=str(ROOT / ".env.example"))
        r = subprocess.run(["make", "-n", "--no-print-directory", *args], capture_output=True, text=True, cwd=ROOT, env=e)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.replace('"', "")  # the recipes quote their arguments so an empty one reaches the script's refusal

    def test_OM_33_chaos_targets_call_the_script(self):
        self.assertIn("scripts/chaos.py cut ledger-postgres", self.make_n("chaos-cut", "LINK=ledger-postgres"))
        self.assertIn("scripts/chaos.py restore gateway-redis", self.make_n("chaos-restore", "LINK=gateway-redis"))
        self.assertIn("scripts/chaos.py latency ledger-kafka 300", self.make_n("chaos-latency", "LINK=ledger-kafka", "MS=300"))
        self.assertIn("scripts/chaos.py stop opa", self.make_n("chaos-stop", "SVC=opa"))
        self.assertIn("scripts/chaos.py start opa", self.make_n("chaos-start", "SVC=opa"))

    def test_OM_33_up_adds_the_routing_file_only_with_the_chaos_profile(self):
        self.assertIn("-f infra/compose/chaos.yml", self.make_n("up", "PROFILES=core app chaos"))
        self.assertNotIn("chaos.yml", self.make_n("up", "PROFILES=core app"))


def config(*, chaos: bool, kafka: str = "") -> dict:
    tmp = Path(tempfile.mkdtemp())
    try:
        env = tmp / ".env"
        subprocess.run([sys.executable, str(ROOT / "scripts/bootstrap_env.py"), "--path", str(env)], check=True, capture_output=True)
        env.write_text(re.sub(r"(?m)^LEDGER_KAFKA_BOOTSTRAP=.*$", f"LEDGER_KAFKA_BOOTSTRAP={kafka}", env.read_text()))
        cmd = ["docker", "compose", "-f", str(COMPOSE_FILE)] + (["-f", str(CHAOS_FILE)] if chaos else []) + ["--env-file", str(env)]
        for p in ("core", "app", "events") + (("chaos",) if chaos else ()):
            cmd += ["--profile", p]
        r = subprocess.run(cmd + ["config", "--format", "json"], capture_output=True, text=True, cwd=ROOT)
        if r.returncode != 0:
            raise AssertionError(f"docker compose config failed: {r.stderr[:300]}")
        return json.loads(r.stdout)["services"]
    finally:
        shutil.rmtree(tmp)


class Routing(unittest.TestCase):
    def test_OM_33_toxiproxy_has_exactly_the_four_links(self):
        proxies = json.loads((ROOT / "infra/toxiproxy/toxiproxy.json").read_text())
        self.assertEqual({p["name"]: p["upstream"] for p in proxies}, LINKS)
        self.assertTrue(all(p["enabled"] for p in proxies))

    @unittest.skipUnless(shutil.which("docker") or os.environ.get("CI"), "docker not installed")
    def test_OM_33_chaos_routes_every_link_through_toxiproxy(self):
        s = config(chaos=True, kafka="kafka:29092")
        self.assertIn("//toxiproxy:15432/", s["ledger"]["environment"]["SPRING_DATASOURCE_URL"])
        self.assertEqual(s["ledger"]["environment"]["LEDGER_KAFKA_BOOTSTRAP"], "toxiproxy:19092")
        self.assertEqual(s["gateway"]["environment"]["GATEWAY_REDIS_URI"], "redis://toxiproxy:16379")
        self.assertEqual(s["gateway"]["environment"]["GATEWAY_LEDGER_URL"], "http://toxiproxy:18081")  # KG-14 6.1
        for svc in ("ledger", "gateway"):
            self.assertEqual(s[svc]["depends_on"]["toxiproxy"]["condition"], "service_healthy", svc)
        # migrations are not a fault target: Flyway always reaches postgres directly
        self.assertIn("//postgres:5432/", s["ledger-migrate"]["environment"]["SPRING_DATASOURCE_URL"])
        self.assertIn("CHAOS://toxiproxy:19092", s["kafka"]["environment"]["KAFKA_ADVERTISED_LISTENERS"])

    @unittest.skipUnless(shutil.which("docker") or os.environ.get("CI"), "docker not installed")
    def test_OM_33_kafka_stays_off_when_the_ledger_has_no_kafka(self):
        self.assertEqual(config(chaos=True)["ledger"]["environment"]["LEDGER_KAFKA_BOOTSTRAP"], "")

    @unittest.skipUnless(shutil.which("docker") or os.environ.get("CI"), "docker not installed")
    def test_OM_33_without_chaos_every_link_is_direct(self):
        s = config(chaos=False, kafka="kafka:29092")
        self.assertIn("//postgres:5432/", s["ledger"]["environment"]["SPRING_DATASOURCE_URL"])
        self.assertEqual(s["ledger"]["environment"]["LEDGER_KAFKA_BOOTSTRAP"], "kafka:29092")
        self.assertEqual(s["gateway"]["environment"]["GATEWAY_REDIS_URI"], "redis://redis:6379")
        self.assertEqual(s["gateway"]["environment"]["GATEWAY_LEDGER_URL"], "http://ledger:8081")



class LiveProbe(unittest.TestCase):
    """#188 CI: the live test's routing probe ran `compose exec` with only `--profile app`, so compose rejected the
    project (gateway depends on core's redis), stdout was empty and the Kafka case failed with routing correct."""

    def test_OM_33_kafka_route_probe_names_every_chaos_profile(self):
        import importlib.util
        from unittest import mock
        spec = importlib.util.spec_from_file_location("om33_live", ROOT / "tests/chaos/test_om_33_live.py")
        live = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(live)
        cs = importlib.util.spec_from_file_location("om33_chaos", SCRIPT)
        chaos = importlib.util.module_from_spec(cs)
        cs.loader.exec_module(chaos)
        done = subprocess.CompletedProcess([], 0, "toxiproxy:19092\n", "")
        with mock.patch.object(live.subprocess, "run", return_value=done) as run:
            self.assertEqual(live.kafka_route()[0], True)
        argv = run.call_args.args[0]
        profiles = [argv[i + 1] for i, a in enumerate(argv) if a == "--profile"]
        self.assertEqual(sorted(profiles), sorted(chaos.PROFILES))

if __name__ == "__main__":
    unittest.main()
