"""OM-25 repo settings as code (§19 §21): .github/settings.json vs live GitHub, fail closed.
Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""
import copy
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import gh_settings  # noqa: E402  # pyright: ignore[reportMissingImports]

REPO = "omunite215/Project_SecondLine"
SETTINGS = json.loads((ROOT / ".github/settings.json").read_text())
LIVE_API = json.loads((ROOT / "tests/kit/fixtures/om_25_live.json").read_text())  # raw `gh api` responses, 2026-10-28


def as_live(settings: dict) -> dict:
    """settings.json in fetch_live's shape (it also reports repo-level secret names)."""
    return dict(copy.deepcopy(settings), repo_secrets=[])


class FakeGh:
    """Replays recorded `gh api` responses; records every call so tests can assert reads vs writes."""

    def __init__(self, responses: dict, fail: bool = False):
        self.responses, self.fail, self.calls = responses, fail, []

    def __call__(self, method: str, endpoint: str, _body: dict | None = None):
        self.calls.append((method, endpoint))
        if self.fail:
            raise gh_settings.SettingsError(f"gh api {endpoint}: HTTP 401")
        if method != "GET":
            return {}
        if endpoint not in self.responses:
            raise gh_settings.SettingsError(f"gh api {endpoint}: HTTP 404")
        return copy.deepcopy(self.responses[endpoint])


def run_cli(*args: str, gh: FakeGh) -> tuple[int, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = gh_settings.main(list(args), gh=gh)
    return rc, buf.getvalue()


class Diff(unittest.TestCase):
    def test_OM_25_identical_settings_no_diff(self):
        self.assertEqual(gh_settings.diff(SETTINGS, as_live(SETTINGS)), [])

    def test_OM_25_today_live_reports_seven_gaps(self):
        live = gh_settings.fetch_live(REPO, SETTINGS, gh=FakeGh(LIVE_API))
        lines = gh_settings.diff(SETTINGS, live)
        self.assertEqual(len(lines), 7, lines)
        self.assertIn("actions_policies.Primary: missing", lines)
        self.assertTrue(lines[0].startswith("labels.ai-review: missing"), lines)
        self.assertTrue(any(l.startswith("rulesets.main.bypass_actors: expected []") for l in lines), lines)
        self.assertTrue(any(l.startswith("rulesets.main.rules:") and '"require_last_push_approval": false' in l
                            for l in lines), lines)
        for name in ("merge-gate", "gate-tags-create", "gate-tags-immutable"):
            self.assertIn(f"rulesets.{name}: missing", lines)

    def test_OM_25_volatile_fields_ignored(self):
        bare = SETTINGS["rulesets"][0]
        raw = dict(copy.deepcopy(bare), id=1, node_id="x", created_at="t", updated_at="t", _links={},
                   source="r", source_type="Repository", current_user_can_bypass="never")
        self.assertEqual(gh_settings.normalize_ruleset(raw), gh_settings.normalize_ruleset(bare))

    def test_OM_25_rule_order_ignored(self):
        live = as_live(SETTINGS)
        live["rulesets"][0]["rules"].reverse()
        live["rulesets"] = [gh_settings.normalize_ruleset(r) for r in live["rulesets"]]
        self.assertEqual(gh_settings.diff(SETTINGS, live), [])

    def test_OM_25_extra_live_ruleset_reported(self):
        live = as_live(SETTINGS)
        live["rulesets"].append(dict(copy.deepcopy(SETTINGS["rulesets"][1]), name="foo"))
        self.assertIn("rulesets.foo: not in settings.json", gh_settings.diff(SETTINGS, live))

    def test_OM_25_extra_collaborator_reported(self):
        live = as_live(SETTINGS)
        live["collaborators"]["mallory"] = "admin"
        self.assertIn("collaborators.mallory: not in settings.json", gh_settings.diff(SETTINGS, live))

    def test_OM_25_extra_github_default_labels_are_fine(self):
        live = as_live(SETTINGS)
        live["labels"] = ["bug", "ai-review", "dependencies"]
        self.assertEqual(gh_settings.diff(SETTINGS, live), [])


    def test_OM_25_review_token_as_repo_secret_reported(self):
        # A repo secret is readable by any workflow on a same-repo PR; the token belongs in the environment only.
        api = copy.deepcopy(LIVE_API)
        api[f"repos/{REPO}/actions/secrets?per_page=100"] = {"total_count": 1, "secrets": [{"name": "CLAUDE_CODE_OAUTH_TOKEN"}]}
        lines = gh_settings.diff(SETTINGS, gh_settings.fetch_live(REPO, SETTINGS, gh=FakeGh(api)))
        self.assertIn("repo_secrets.CLAUDE_CODE_OAUTH_TOKEN: must be an environment secret only", lines)


class ActionsPolicies(unittest.TestCase):
    """pull_request_target is blocked on public repos unless an Actions policy allows it (claude-review, 12-06)."""

    R = f"repos/{REPO}"

    def _api(self, mutate=None) -> dict:
        api = FailClosed._api_matching_settings()
        if mutate:
            mutate(api[f"{self.R}/actions/policies/100"])
        return api

    def test_OM_25_matching_policy_no_gap(self):
        self.assertEqual(gh_settings.diff(SETTINGS, gh_settings.fetch_live(REPO, SETTINGS, gh=FakeGh(self._api()))),
                         [])

    def test_OM_25_policy_event_drift_reported(self):
        def drop_prt(p):
            ev = p["rules"][0]["parameters"]["allowed_events"]
            ev.remove("pull_request_target")
        lines = gh_settings.diff(SETTINGS, gh_settings.fetch_live(REPO, SETTINGS, gh=FakeGh(self._api(drop_prt))))
        self.assertEqual([l.split(":")[0] for l in lines], ["actions_policies.Primary.rules"], lines)

    def test_OM_25_policy_left_in_evaluate_reported(self):
        lines = gh_settings.diff(SETTINGS, gh_settings.fetch_live(
            REPO, SETTINGS, gh=FakeGh(self._api(lambda p: p.update(enforcement="evaluate")))))
        self.assertEqual(lines, ['actions_policies.Primary.enforcement: expected "active" got "evaluate"'])

    def test_OM_25_event_order_and_volatile_fields_ignored(self):
        def shuffle(p):
            p["rules"][0]["parameters"]["allowed_events"].reverse()
            p.update(updated_at="later", node_id="other")
        self.assertEqual(gh_settings.diff(SETTINGS, gh_settings.fetch_live(
            REPO, SETTINGS, gh=FakeGh(self._api(shuffle)))), [])

    def test_OM_25_extra_live_policy_reported(self):
        api = self._api()
        api[f"{self.R}/actions/policies"]["policies"].append({"id": 7, "name": "Stray"})
        api[f"{self.R}/actions/policies/7"] = dict(copy.deepcopy(SETTINGS["actions_policies"][0]), name="Stray", id=7)
        lines = gh_settings.diff(SETTINGS, gh_settings.fetch_live(REPO, SETTINGS, gh=FakeGh(api)))
        self.assertEqual(lines, ["actions_policies.Stray: not in settings.json"])

    def test_OM_25_apply_never_writes_policies_and_lists_them_as_manual(self):
        gh = FakeGh(LIVE_API)
        rc, out = run_cli("apply", "--yes", gh=gh)
        self.assertEqual(rc, 0)
        self.assertFalse([e for m, e in gh.calls if m != "GET" and "actions/policies" in e])
        self.assertIn("actions_policies.Primary: missing", out)


class FailClosed(unittest.TestCase):
    def test_OM_25_missing_bypass_field_fails_closed(self):
        raw = copy.deepcopy(SETTINGS["rulesets"][0])
        del raw["bypass_actors"]
        with self.assertRaisesRegex(gh_settings.SettingsError, "admin view required"):
            gh_settings.normalize_ruleset(raw)
        api = copy.deepcopy(LIVE_API)
        del api[f"repos/{REPO}/rulesets/25804326"]["bypass_actors"]  # what a non-admin (Kunal) is served
        rc, out = run_cli("check", gh=FakeGh(api))
        self.assertEqual(rc, 1)
        self.assertIn("admin view required", out)
        self.assertNotIn("OK", out)

    def test_OM_25_gh_failure_fails_closed(self):
        rc, out = run_cli("check", gh=FakeGh(LIVE_API, fail=True))
        self.assertEqual(rc, 1)
        self.assertNotIn("OK", out)

    def test_OM_25_check_ok_when_live_matches(self):
        gh = FakeGh(LIVE_API)
        live = gh_settings.fetch_live(REPO, SETTINGS, gh=gh)
        self.assertNotEqual(gh_settings.diff(SETTINGS, live), [])  # sanity: today is not OK
        rc, out = run_cli("check", gh=FakeGh(self._api_matching_settings()))
        self.assertEqual((rc, out.strip()), (0, "OK"))

    @staticmethod
    def _api_matching_settings() -> dict:
        api = copy.deepcopy(LIVE_API)
        R = f"repos/{REPO}"
        api[f"{R}/labels?per_page=100"].append({"name": "ai-review"})
        api[f"{R}/actions/policies"] = {"total_count": len(SETTINGS["actions_policies"]), "policies": []}
        for i, pol in enumerate(SETTINGS["actions_policies"], start=100):
            api[f"{R}/actions/policies"]["policies"].append({"id": i, "name": pol["name"]})
            api[f"{R}/actions/policies/{i}"] = dict(copy.deepcopy(pol), id=i, node_id="n", _links={},
                                                    source_type="Repository", created_at="t", updated_at="t")
        api[f"{R}/rulesets"] = []
        for i, rs in enumerate(SETTINGS["rulesets"], start=1):
            api[f"{R}/rulesets"].append({"id": i, "name": rs["name"]})
            api[f"{R}/rulesets/{i}"] = dict(copy.deepcopy(rs), id=i, node_id="n", _links={})
        return api


class Apply(unittest.TestCase):
    def test_OM_25_apply_without_yes_only_reads(self):
        gh = FakeGh(LIVE_API)
        rc, out = run_cli("apply", gh=gh)
        self.assertEqual(rc, 0)
        self.assertTrue(gh.calls and all(m == "GET" for m, _ in gh.calls), gh.calls)
        self.assertIn("--yes", out)

    def test_OM_25_apply_yes_creates_gate_before_dropping_bypass(self):
        gh = FakeGh(LIVE_API)
        rc, _ = run_cli("apply", "--yes", gh=gh)
        self.assertEqual(rc, 0)
        writes = [(m, e) for m, e in gh.calls if m != "GET"]
        R = f"repos/{REPO}"
        self.assertEqual(writes, [("POST", f"{R}/rulesets")] * 3 + [("POST", f"{R}/labels"),
                                                                    ("PUT", f"{R}/rulesets/25804326")])

    def test_OM_25_apply_never_touches_people_or_secrets(self):
        gh = FakeGh(LIVE_API)
        run_cli("apply", "--yes", gh=gh)
        for _, endpoint in gh.calls:
            self.assertNotRegex(endpoint, r"collaborators/|secrets/|environments/[^/]+$")


if __name__ == "__main__":
    unittest.main()
