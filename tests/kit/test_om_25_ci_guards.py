"""OM-25 CI guards (§19 §21): pin the merge model in .github/settings.json and keep CI config consistent.
No network. Stdlib only, like the kit: python3 -m unittest discover -s tests/kit"""
import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = json.loads((ROOT / ".github/settings.json").read_text())
WORKFLOWS = ROOT / ".github/workflows"
ADMIN = {"actor_id": 5, "actor_type": "RepositoryRole"}
GITHUB_ACTIONS_APP = 15368


def ruleset(name: str) -> dict:
    return next(r for r in SETTINGS["rulesets"] if r["name"] == name)


def rule(rs: dict, rtype: str) -> dict:
    return next(r for r in rs["rules"] if r["type"] == rtype)


def top_block(text: str, key: str) -> list[str]:
    """Lines of a top-level YAML block (`key:` at column 0) up to the next top-level key."""
    lines, out, inside = text.splitlines(), [], False
    for line in lines:
        if re.match(rf"^{re.escape(key)}:", line):
            inside = True
            out.append(line)
            continue
        if inside and re.match(r"^\S", line):
            break
        if inside:
            out.append(line)
    return out


def triggers(text: str) -> set[str]:
    block = top_block(text, "on")
    inline = re.match(r"^on:\s*\[(.*)\]", block[0]) if block else None
    if inline:
        return {t.strip() for t in inline.group(1).split(",")}
    return {m.group(1) for l in block[1:] if (m := re.match(r"^  ([\w-]+):?\s*$", l))}


def sub_blocks(block: list[str]) -> dict[str, list[str]]:
    """2-space-indented keys of a top-level block → their deeper-indented lines."""
    out: dict[str, list[str]] = {}
    key = None
    for l in block[1:]:
        if m := re.match(r"^  ([\w-]+):", l):
            key = m.group(1)
            out[key] = []
        elif key and re.match(r"^   ", l):
            out[key].append(l)
    return out


def always_on_pr_contexts(text: str) -> set[str]:
    """Check contexts a workflow reports on EVERY pull_request: unfiltered trigger, job without `if:`;
    the context is the job's `name:` when set, else its id."""
    if "pull_request" not in triggers(text):
        return set()
    if sub_blocks(top_block(text, "on")).get("pull_request"):  # paths/branches/types filters
        return set()
    out = set()
    for job, lines in sub_blocks(top_block(text, "jobs")).items():
        keys = {m.group(1): m.group(2).strip() for l in lines if (m := re.match(r"^    ([\w-]+):(.*)$", l))}
        gated = re.fullmatch(r"needs\.changes\.outputs\.[\w-]+ == 'true'", keys.get("if", ""))
        if "if" not in keys or (gated and keys.get("needs") == "changes"):
            out.add(keys.get("name") or job)
    return out


BUILD_FILES = {"build.gradle.kts": {"gradle"}, "pyproject.toml": {"uv", "pip"}, "package.json": {"npm"}}


def dependabot_entries(text: str) -> set[tuple[str, str]]:
    return set(re.findall(r'package-ecosystem:\s*"?([\w-]+)"?\s*\n\s*directory:\s*"?([^"\n]+)"?', text))


def dependabot_gaps(text: str, files: list[str]) -> list[str]:
    """Build files (repo-relative) without a Dependabot entry. A root gradle entry covers every Gradle
    subproject when the root settings.gradle.kts exists (one multi-project build)."""
    entries, gaps = dependabot_entries(text), []
    for f in files:
        name, rel = Path(f).name, Path(f).parent.as_posix()
        if name not in BUILD_FILES:
            continue
        d = "/" if rel == "." else f"/{rel}"
        covered = any((e, d) in entries for e in BUILD_FILES[name])
        if name == "build.gradle.kts" and "settings.gradle.kts" in files and ("gradle", "/") in entries:
            covered = True
        if name == "pyproject.toml" and rel in uv_workspace_members() and ("uv", "/") in entries:
            covered = True  # one uv workspace, one root uv.lock: the root entry bumps every member's pins
        if not covered:
            gaps.append(f"{f}: add a dependabot entry ({'|'.join(sorted(BUILD_FILES[name]))}, {d})")
    return gaps


def uv_workspace_members() -> set[str]:
    """Member directories of the root uv workspace (they share the root uv.lock)."""
    import tomllib

    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return set(data.get("tool", {}).get("uv", {}).get("workspace", {}).get("members", []))


def tracked(name: str) -> list[Path]:
    out = subprocess.run(["git", "ls-files", f"*{name}", name], cwd=ROOT, capture_output=True, text=True,
                         check=True).stdout.split()
    return [ROOT / p for p in out if "node_modules/" not in p and Path(p).name == name]


class MergeModel(unittest.TestCase):
    def test_OM_25_main_ruleset_has_no_bypass(self):
        main = ruleset("main")
        self.assertEqual(main["bypass_actors"], [])
        self.assertEqual(main["conditions"]["ref_name"]["include"], ["~DEFAULT_BRANCH"])
        self.assertEqual(main["enforcement"], "active")
        pr = rule(main, "pull_request")["parameters"]
        self.assertGreaterEqual(pr["required_approving_review_count"], 1)
        for k in ("require_code_owner_review", "dismiss_stale_reviews_on_push", "required_review_thread_resolution",
                  "require_last_push_approval"):
            self.assertIs(pr[k], True, k)
        self.assertEqual(pr["allowed_merge_methods"], ["squash"])
        checks = rule(main, "required_status_checks")["parameters"]
        # Not strict (Om, 2026-12-16): strict made every merge stale every other PR and re-ran all CI on each. A PR's
        # CI runs on its merge commit with main; the push-to-main run is the integration net (see CiConsistency).
        self.assertIs(checks["strict_required_status_checks_policy"], False)
        for c in checks["required_status_checks"]:  # only the GitHub Actions app may report it, not a commit status
            self.assertEqual(c.get("integration_id"), GITHUB_ACTIONS_APP, c)
        self.assertTrue(checks["required_status_checks"])
        self.assertEqual({r["type"] for r in main["rules"]} >= {"deletion", "non_fast_forward"}, True)

    def test_OM_25_only_admin_can_merge(self):
        gate = ruleset("merge-gate")
        self.assertEqual(gate["enforcement"], "active")
        self.assertEqual(gate["conditions"]["ref_name"]["include"], ["~DEFAULT_BRANCH"])
        self.assertEqual(gate["rules"], [{"type": "update"}])
        self.assertEqual(gate["bypass_actors"], [dict(ADMIN, bypass_mode="pull_request")])

    def test_OM_25_gate_tags_immutable(self):
        imm, create = ruleset("gate-tags-immutable"), ruleset("gate-tags-create")
        for rs in (imm, create):
            self.assertEqual((rs["target"], rs["enforcement"]), ("tag", "active"))
            self.assertEqual(rs["conditions"]["ref_name"]["include"], ["refs/tags/m*"])
        self.assertEqual({r["type"] for r in imm["rules"]}, {"update", "deletion", "non_fast_forward"})
        self.assertEqual(imm["bypass_actors"], [])
        self.assertEqual(create["rules"], [{"type": "creation"}])
        self.assertEqual(create["bypass_actors"], [dict(ADMIN, bypass_mode="always")])

    def test_OM_25_both_people_are_code_owners(self):
        # Om's PRs are approved by Kunal; that approval must count as code-owner review explicitly,
        # not via GitHub's author-is-owner behaviour observed on PR #1.
        owners = [l for l in (ROOT / ".github/CODEOWNERS").read_text().splitlines() if l.startswith("*")]
        self.assertEqual(owners, ["*   @omunite215 @kunalgupta06"])

    def test_OM_25_no_ruleset_bypass_beyond_admin(self):
        for rs in SETTINGS["rulesets"]:
            for actor in rs["bypass_actors"]:
                self.assertEqual({k: actor[k] for k in ADMIN}, ADMIN, rs["name"])


class WorkflowParser(unittest.TestCase):
    WF = "on:\n  pull_request:\n{filters}jobs:\n  java:\n{name}    runs-on: ubuntu-latest\n"

    def test_OM_25_check_context_is_job_name_when_set(self):
        text = self.WF.format(filters="", name="    name: Java build\n")
        self.assertEqual(always_on_pr_contexts(text), {"Java build"})

    def test_OM_25_filtered_pull_request_trigger_is_not_always_on(self):
        text = self.WF.format(filters="    paths: [services/**]\n", name="")
        self.assertEqual(always_on_pr_contexts(text), set())

    def test_OM_25_job_with_if_is_not_always_on(self):
        text = self.WF.format(filters="", name="    if: github.actor != 'x'\n")
        self.assertEqual(always_on_pr_contexts(text), set())

    def test_OM_25_plain_job_is_always_on(self):
        self.assertEqual(always_on_pr_contexts(self.WF.format(filters="", name="")), {"java"})

    def test_OM_01_changes_gated_job_is_always_on(self):
        # A job skipped by this exact `if:` reports "skipped", which satisfies a required check (OM-01 D1).
        gated = "    needs: changes\n    if: needs.changes.outputs.java == 'true'\n"
        self.assertEqual(always_on_pr_contexts(self.WF.format(filters="", name=gated)), {"java"})

    def test_OM_01_other_if_still_excluded(self):
        for cond in ("    needs: changes\n    if: needs.changes.outputs.java == 'true' || false\n",
                     "    if: needs.changes.outputs.java == 'true'\n",  # no needs: changes → skipped forever
                     "    needs: changes\n    if: always()\n"):
            self.assertEqual(always_on_pr_contexts(self.WF.format(filters="", name=cond)), set(), cond)


class DependabotGaps(unittest.TestCase):
    ROOT_GRADLE = 'updates:\n  - package-ecosystem: gradle\n    directory: "/"\n'

    def test_OM_01_gradle_root_entry_covers_subprojects(self):
        files = ["settings.gradle.kts", "build.gradle.kts", "services/ledger/build.gradle.kts"]
        self.assertEqual(dependabot_gaps(self.ROOT_GRADLE, files), [])

    def test_OM_01_gradle_subproject_without_root_settings_is_a_gap(self):
        self.assertEqual(len(dependabot_gaps(self.ROOT_GRADLE, ["services/ledger/build.gradle.kts"])), 1)

    def test_OM_01_npm_needs_its_own_directory(self):
        self.assertEqual(len(dependabot_gaps(self.ROOT_GRADLE, ["apps/console/package.json"])), 1)


class CiConsistency(unittest.TestCase):
    def test_OM_25_main_runs_are_never_cancelled_by_the_next_merge(self):
        """Without strict, the push-to-main run is the only check of the combined result; back-to-back merges must
        not cancel it. PR runs may still cancel their own superseded pushes."""
        import yaml
        wf = yaml.safe_load((WORKFLOWS / "ci.yml").read_text())
        cancel = str(wf["concurrency"]["cancel-in-progress"])
        self.assertNotEqual(cancel, "True")
        self.assertIn("github.event_name == 'pull_request'", cancel)
        # One pending run per group: a shared main group would drop the middle of three quick merges even without
        # cancel-in-progress, so each main run gets its own group (its sha).
        self.assertIn("github.sha", wf["concurrency"]["group"])

    def test_OM_25_required_checks_are_pr_jobs(self):
        pr_jobs = set()
        for wf in WORKFLOWS.glob("*.yml"):
            pr_jobs |= always_on_pr_contexts(wf.read_text())
        self.assertIn("kit", pr_jobs)  # sanity: the parser sees today's only check
        contexts = [c["context"] for c in rule(ruleset("main"), "required_status_checks")["parameters"]
                    ["required_status_checks"]]
        for c in contexts:
            self.assertIn(c, pr_jobs, f"required check {c!r} isn't reported on every PR — every merge would block")

    def test_OM_25_every_pr_job_is_a_required_check(self):
        """The reverse direction: a ci.yml job that runs on every PR but isn't required can be red and still merge
        (python was in ci.yml from KG-01 but never required). kit-checks' jobs count too."""
        contexts = {c["context"] for c in rule(ruleset("main"), "required_status_checks")["parameters"]
                    ["required_status_checks"]}
        pr_jobs = set()
        for wf in ("ci.yml", "kit-checks.yml"):
            pr_jobs |= always_on_pr_contexts((WORKFLOWS / wf).read_text())
        self.assertEqual(sorted(pr_jobs - contexts), [], "PR jobs that are not required checks")

    def test_OM_25_ai_review_label_matches_workflow(self):
        self.assertIn("ai-review", SETTINGS["labels"])
        text = (WORKFLOWS / "claude-review.yml").read_text()
        self.assertEqual(triggers(text), {"pull_request_target"})
        self.assertIn("github.event.label.name == 'ai-review'", text)
        self.assertIn("github.event.sender.login == 'omunite215'", text)
        self.assertIn("environment: claude-review", text)
        self.assertNotRegex(text, r"^\s+ref:", "never check out the PR head under pull_request_target")

    def test_OM_25_ai_review_allows_exactly_the_review_commands_tools(self):
        # Default permission mode (not the action's auto mode, which lets a classifier decide tool calls on untrusted PR
        # content), so a print session may use only --allowedTools. History: the plugin's code-review command ran
        # free-form shell and failed three different ways (todo tool, its no-findings `gh pr comment`, compound
        # `gh pr diff | …` refused in run 49745960652). Since then (Om 2026-12-16) the workflow fetches the PR itself and
        # Claude gets our fixed prompt with no Bash at all: it reads the checkout + .review/ and posts inline comments.
        text = (WORKFLOWS / "claude-review.yml").read_text()
        args = re.search(r"(?m)^\s+claude_args: '(.*)'$", text)
        self.assertIsNotNone(args, "claude_args line")
        self.assertIn("--permission-mode default", args.group(1))
        allowed = re.search(r'--allowedTools "([^"]*)"', args.group(1))
        self.assertIsNotNone(allowed, "--allowedTools list")
        self.assertEqual(sorted(x.strip() for x in allowed.group(1).split(",")), sorted([
            "mcp__github_inline_comment__create_inline_comment", "Read(./**)", "Glob(./**)", "Grep(./**)",
        ]))
        self.assertNotIn("Bash", allowed.group(1))  # no shell: nothing for injected PR text to run or post with
        self.assertNotIn("Agent", allowed.group(1))
        # No free-form posting command (security review on #216): posting is the inline-comment tool only.
        self.assertNotIn("gh pr comment", args.group(1))
        # Security review on #225: reads only inside the checkout, and the token-bearing places denied outright
        # (/proc/self/environ holds CLAUDE_CODE_OAUTH_TOKEN and the job token; an inline comment would publish them).
        denied = re.search(r'--disallowedTools "([^"]*)"', args.group(1))
        self.assertIsNotNone(denied, "--disallowedTools list")
        deny = {x.strip() for x in denied.group(1).split(",")}
        for tool in ("Read", "Glob", "Grep"):
            for path in ("//proc/**", "//sys/**", "//etc/**", "//root/**", "//tmp/**", "//home/runner/work/_temp/**",
                         "~/.claude/**", "~/.config/**", "~/.ssh/**", "~/.docker/**", "~/.git-credentials",
                         "~/.gitconfig", "~/.netrc", "~/.npmrc"):
                self.assertIn(f"{tool}({path})", deny)
            # Run 49757828083 (#249): `~/**` is /home/runner/**, which contains the checkout (/home/runner/work/...);
            # deny beats allow, so every Read/Glob/Grep of the repo was refused. Only home dot-dirs are denied now;
            # anything else outside ./** is still refused because it isn't allowed (default mode, no prompts).
            self.assertNotIn(f"{tool}(~/**)", deny)
            self.assertFalse(any(d.startswith(f"{tool}(//home/runner/work/**") or d == f"{tool}(//home/**)" for d in deny))
        # The job's GITHUB_TOKEN is not left in the checkout's git config for a session to read.
        self.assertRegex(text, r"(?m)^\s+persist-credentials: false(\s+#.*)?$")

    def test_OM_25_ai_review_reports_denied_tools_by_name_only(self):
        # Runs 49692944964 and 49733176874 ended success with permission denials and posted nothing; the action hides
        # its output (show_full_output stays off on this public repo), so a step prints which tools were refused:
        # the tool name and, for Bash, at most two plain lowercase command words, never tool input or model text.
        text = (WORKFLOWS / "claude-review.yml").read_text()
        self.assertRegex(text, r"(?m)^\s+(- )?id: review$")
        step = text[text.index("name: Denied tools"):]
        self.assertIn("if: always()", step)
        self.assertIn("steps.review.outputs.execution_file", step)
        self.assertIn(".permission_denials[]?", step)
        self.assertIn(".tool_name", step)
        self.assertIn(".tool_input.command", step)
        # Model-written command text is untrusted (security review on #225): at most three words (run 49740733009
        # logged "Bash gh pr", too few to tell the expected `gh pr comment` from anything else), each a plain lowercase
        # word or "?", and the tool name is charset-checked, so no token or "::" workflow command is printed.
        self.assertIn("[0:3]", step)
        self.assertIn('test("^[a-z][a-z-]{0,15}$")', step)
        self.assertIn('test("^[A-Za-z0-9_]{1,64}$")', step)
        self.assertNotIn("[0:4]", step)
        self.assertNotIn("show_full_output", text)

    def test_OM_25_ai_review_always_posts_a_fixed_text_summary(self):
        # OM-25 done = a review is visibly posted. The prompt posts only inline comments, so the workflow posts one
        # summary itself: fixed text + the count of this run's inline comments + the sanitized denied line.
        # Every untrusted value reaches the script through env, never ${{ }} inside run (script injection).
        import yaml
        wf = yaml.safe_load((WORKFLOWS / "claude-review.yml").read_text())
        steps = {s.get("name") or s.get("id"): s for s in wf["jobs"]["review"]["steps"]}
        summary = steps["Summary comment"]
        self.assertIn("always()", summary["if"])
        self.assertNotIn("${{", summary["run"])
        self.assertNotIn("${{", steps["Denied tools"]["run"])
        self.assertIn('gh pr comment "$PR" --repo "$REPO" --body', summary["run"])
        self.assertIn("No high-signal issues found", summary["run"])
        self.assertIn("Treat this PR as not AI-reviewed", summary["run"])
        self.assertEqual(summary["env"]["DENIED"], "${{ steps.denied.outputs.line }}")
        # "no issues" only when the review step succeeded and NOTHING was refused: with no Bash, any denial means the
        # session tried something outside the review, so the result is not trusted.
        self.assertIn('[ "$DENIED" = "no denials" ]', summary["run"])
        self.assertNotIn("gh pr comment\" ]", summary["run"].replace('--body', ''))
        self.assertNotIn("denied: Bash", summary["run"])
        self.assertNotIn("${DENIED:-no denials}", summary["run"])
        self.assertEqual(wf["permissions"], {"contents": "read", "pull-requests": "write", "issues": "read"})

    def test_OM_25_ai_review_fetches_the_pr_and_uses_our_prompt(self):
        # The workflow, not the model, fetches the diff and description with the job token into the checkout
        # (.review/, readable under Read(./**)); sizes are capped. No plugin: the prompt is ours, fixed, and says the
        # fetched files are untrusted data. The checkout is base (main), so CLAUDE.md comes from main.
        import yaml
        wf = yaml.safe_load((WORKFLOWS / "claude-review.yml").read_text())
        steps = wf["jobs"]["review"]["steps"]
        names = [s.get("name") or s.get("id") for s in steps]
        fetch = next(s for s in steps if s.get("name") == "Fetch PR")
        self.assertLess(names.index("Fetch PR"), names.index("review"))
        self.assertNotIn("${{", fetch["run"])
        self.assertEqual(set(fetch["env"]), {"GH_TOKEN", "REPO", "PR"})
        self.assertIn('gh pr diff "$PR" --repo "$REPO"', fetch["run"])
        self.assertIn('gh pr view "$PR" --repo "$REPO"', fetch["run"])
        self.assertIn(".review/pr.diff", fetch["run"])
        self.assertIn(".review/pr.json", fetch["run"])
        self.assertIn("head -c", fetch["run"])  # a huge PR can't blow the context or the runner
        review = next(s for s in steps if s.get("id") == "review")["with"]
        self.assertNotIn("plugins", review)
        self.assertNotIn("plugin_marketplaces", review)
        prompt = review["prompt"]
        self.assertIn(".review/pr.diff", prompt)
        self.assertIn("untrusted", prompt)
        self.assertIn("no shell", prompt)  # run 49757828083: the model tried Bash, a denial that fails the review
        self.assertIn("mcp__github_inline_comment__create_inline_comment", prompt)
        self.assertNotIn("/code-review", prompt)

    def test_OM_25_pull_request_target_policy_is_declared(self):
        # GitHub blocks pull_request_target on public repos unless an Actions policy allows it (every claude-review
        # run from 2026-12-06 was a startup_failure). The policy is scoped to claude-review.yml alone.
        pols = [p for p in SETTINGS["actions_policies"] if p["enforcement"] == "active"]
        allowing = [p for p in pols
                    if p["conditions"]["workflow_path"]["include"] == [".github/workflows/claude-review.yml"]
                    and any(r["type"] == "restrict_action_events"
                            and "pull_request_target" in r["parameters"]["allowed_events"] for r in p["rules"])]
        self.assertEqual(len(allowing), 1, pols)

    def test_OM_25_ai_review_uses_the_workflow_token(self):
        # Run 41112559314 (PR #31) failed at "App token exchange failed: 401 Invalid OIDC token": the GitHub App
        # path needs an installation we can't verify. The workflow's own GITHUB_TOKEN (contents: read,
        # pull-requests: write) is no broader, and without the exchange the job needs no OIDC token at all.
        text = (WORKFLOWS / "claude-review.yml").read_text()
        self.assertRegex(text, r"(?m)^\s+github_token: \$\{\{ secrets\.GITHUB_TOKEN \}\}$")
        self.assertNotIn("id-token", text)
        # The token reaches an LLM reading untrusted PR content, so its rights are pinned exactly: the top-level
        # block is the whole set, and no job may widen it with its own permissions: block.
        block = re.search(r"(?m)^permissions:\n((?:  \S.*\n)+)", text)
        self.assertIsNotNone(block, "top-level permissions block")
        self.assertEqual(sorted(block.group(1).split("\n")[:-1]),
                         ["  contents: read", "  issues: read", "  pull-requests: write"])
        self.assertNotRegex(text, r"(?m)^ {4,}permissions:", "a job-level permissions block would override the set")

    def test_OM_25_dependabot_covers_build_files(self):
        text = (ROOT / ".github/dependabot.yml").read_text()
        self.assertIn(("github-actions", "/"), dependabot_entries(text))
        files = [f.relative_to(ROOT).as_posix() for name in BUILD_FILES for f in tracked(name)]
        files += [p for p in ("settings.gradle.kts",) if (ROOT / p).exists()]
        self.assertEqual(dependabot_gaps(text, files), [])

    def test_OM_25_no_dependabot_uv_entry_inside_the_workspace(self):
        # A member-level uv entry bumps the member's pyproject without the shared root uv.lock, so every such PR
        # fails `uv lock --check` (#147 #149 #151 #152 #155) and duplicates the root entry's PRs.
        entries = dependabot_entries((ROOT / ".github/dependabot.yml").read_text())
        inside = sorted(d for e, d in entries if e == "uv" and d.strip("/") in uv_workspace_members())
        self.assertEqual(inside, [])
        self.assertIn(("uv", "/"), entries)

    def test_OM_25_python_bumps_respect_the_14_day_rule(self):
        # KG-08 A1 / KG-10 S2 pin only releases >= 14 days old; Dependabot must not propose younger ones (#161).
        text = (ROOT / ".github/dependabot.yml").read_text()
        block = text.split("package-ecosystem: uv", 1)[1].split("package-ecosystem:", 1)[0]
        m = re.search(r"cooldown:\s*\n\s+default-days:\s*(\d+)", block)
        self.assertIsNotNone(m, "root uv entry needs cooldown.default-days")
        self.assertGreaterEqual(int(m.group(1)), 14)

    def test_OM_25_kit_runs_every_kit_test(self):
        mk = (ROOT / "Makefile").read_text()
        ci = (WORKFLOWS / "kit-checks.yml").read_text()
        self.assertNotIn("test_om_26_*", mk + ci)
        self.assertRegex(mk, r"-p 'test_\*\.py'")
        # CI runs the same target (OM-14: through uv with the pinned modules), over both kit directories
        self.assertRegex(ci, r"run: make kit-test\b")
        self.assertRegex(mk, re.compile(r"^KIT_TESTS \?= tests/security tests/kit$", re.M))


class DocsMatchSettings(unittest.TestCase):
    def test_OM_25_only_the_author_updates_a_branch(self):
        gh = (ROOT / "docs/setup/GITHUB.md").read_text()
        # Verified on PR #16: a merge-only update keeps approvals even when the reviewer does it; pushing
        # *changes* to the other person's PR still deadlocks (last-push approval).
        line = next(l for l in gh.splitlines() if "update-branch" in l)
        self.assertIn("merge-only update keeps", line)
        self.assertIn("never push **changes**", line.lower())

    def test_OM_25_docs_name_every_ruleset(self):
        gh = (ROOT / "docs/setup/GITHUB.md").read_text()
        for needle in (".github/settings.json", "make gh-check", "Break-glass log",
                       *(r["name"] for r in SETTINGS["rulesets"])):
            self.assertIn(needle, gh)
        for doc in ("docs/setup/GITHUB.md", "docs/team/PLAN.md", ".github/CODEOWNERS",
                    ".github/pull_request_template.md", "README.md"):
            self.assertNotRegex((ROOT / doc).read_text(), r"(?i)admin bypass|via (the )?bypass", doc)


if __name__ == "__main__":
    unittest.main()
