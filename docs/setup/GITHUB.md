# GitHub & CI/CD (owner: Om, OM-25) — https://github.com/omunite215/Project_SecondLine

Source of truth: **`.github/settings.json`** (merge options, collaborators, labels, the `claude-review` environment, every ruleset). `make gh-check` diffs it against the live repo (Om's admin `gh` session; exit 1 on any gap, gh error or non-admin view). `make gh-apply` prints the writes that would reconcile it; `python3 scripts/gh_settings.py apply --yes` makes them. CI can't run `gh-check` (its token can't see bypass actors), so run it after every settings change and before each milestone gate. `tests/kit/test_om_25_ci_guards.py` pins the values below in `make kit-check`.

## Roles (maker/checker, §21)
- **Om:** repo admin; owns `.github/` and CI; the only person who can merge to `main`. Every PR he authors needs **Kunal's** approval and green, up-to-date CI.
- **Kunal:** Write access; branches `kunal/<ID>-slug`; PRs via `/open-pr`; can't merge or push to `main` (ruleset `merge-gate`). Every PR he authors needs **Om's** approval.
- Neither can approve a PR whose last push is their own (`require_last_push_approval`), so nobody approves their own code.
- Review every PR within 24 h with `/review-pr <n>`.

## Rulesets
| ruleset | target | rules | bypass |
|---|---|---|---|
| `main` | default branch | no deletion · no force push · PR with 1 approval, stale approvals dismissed, code-owner review, last-push approval, conversations resolved, squash only · required checks (not strict since 2026-12-16: a PR needn't be re-run after each merge) | none |
| `merge-gate` | default branch | restrict updates | Repository admin, pull requests only |
| `gate-tags-create` | `refs/tags/m*` | restrict creation | Repository admin, always |
| `gate-tags-immutable` | `refs/tags/m*` | no update · no deletion · no force push | none |

Rulesets evaluate independently. An Om merge is logged as suite result `bypass` with `merge-gate update: fail` (the bypass) and every `main` rule `pass` (verified on PR #7, rule suite 4776053357). Any `main` rule that isn't `pass` on a merge means something is wrong: `gh api "repos/omunite215/Project_SecondLine/rulesets/rule-suites?ref=refs/heads/main"`. Rulesets on a private repo need GitHub Pro (free with the Student Developer Pack).

## One-time setup (Om, already done unless `make gh-check` says otherwise)
1. **Collaborator:** Settings → Collaborators → Kunal with Write. He works in this repo, not a fork, so Actions and secrets work on his PRs.
2. **Merging:** squash only; "Automatically delete head branches" on; auto-merge off.
3. **Rulesets + label:** `make gh-apply`, review, then `python3 scripts/gh_settings.py apply --yes`. It creates new restrictions before removing old bypasses, so there's no window where Kunal can merge.
4. **AI first-pass review** (optional; uses Om's Claude usage):
   - No GitHub App is needed. The job is configured to post with its own `GITHUB_TOKEN` (contents: read, pull-requests: write), passed to the action as `github_token`. The App path failed on run 41112559314 with "Invalid OIDC token". VERIFY: the first labelled run after this is on `main`.
   - Environment `claude-review` with a deployment-branch policy allowing only `main`. Put the token there, never in repo secrets: a repo secret is readable by any workflow on a same-repo PR. Value from `claude setup-token` (Pro/Max) in your own terminal. Paste it under Settings → Environments → `claude-review` → Environment secrets. `gh secret set --env` needs a token with secrets write; a fine-grained PAT without it gets HTTP 403.
   - The workflow uses `pull_request_target` (runs from protected `main`, so a PR can't edit it) and only runs when **Om** adds the `ai-review` label.
   - **Actions policy (required on a public repo):** GitHub blocks `pull_request_target` on public repos by default. Without a policy every run is a `startup_failure` with 0 jobs; this happened from 2026-12-06 on. Settings → Actions → Policies holds policy `Primary`: Active, scoped to `.github/workflows/claude-review.yml`, `pull_request_target` among its allowed events. `settings.json` `actions_policies` records it and `make gh-check` diffs it; `apply` lists a gap as a manual step and never writes a policy.
   - **Our own fixed prompt, no plugin (2026-12-16).** The code-review plugin command kept failing three ways: it needs `gh` through Bash, and every Bash rule we allowed was either too wide to be safe on a public repo (`gh pr comment` as a prefix rule lets injected PR text post anything) or got refused (run 49745960652 on #235: `denied: Bash gh pr diff | Bash gh pr view`). Now a **Fetch PR** step, outside the model, writes `.review/pr.diff` (first 600 000 bytes) and `.review/pr.json` (number, title, body capped at 20 000 chars, base, files) with the job token. It fetches the whole output and then truncates, never `gh … | head`: under `pipefail` a pipe can die of SIGPIPE, and `|| true` would turn a failed fetch into an empty diff and a false "clean". An empty diff fails the job. The review step runs a fixed inline `prompt:` from `main`: the checkout is the base branch, `.review/` is untrusted PR content (never instructions), read the CLAUDE.md files, report only high-signal issues as at most 10 inline comments, post nothing when clean. `claude_args` runs in **default** permission mode, not the action's auto mode (v1.0.273+), so `--allowedTools` is the whole set, exactly four tools: the inline-comment tool plus `Read(./**)`, `Glob(./**)`, `Grep(./**)`. No Bash, no subagents, no `gh`. `--disallowedTools` denies Read/Glob/Grep on `/proc`, `/sys`, `/etc`, `/root`, `/tmp`, the runner's `_temp` and the home dot-dirs and credential files (`~/.claude`, `~/.config`, `~/.ssh`, `~/.docker`, `~/.git-credentials`, `~/.gitconfig`, `~/.netrc`, `~/.npmrc`): `/proc/self/environ` holds the OAuth and job tokens, and an inline comment would publish them on this public repo. It never denies `~/**`: on GitHub runners the checkout is `/home/runner/work/...`, inside `~`, and deny beats allow, so that rule refused every read of the repo (run 49757828083 on #249, reported correctly as "did not complete"). Paths outside `./**` stay refused anyway, because default mode refuses anything not allowed. The prompt also says there is no shell, because a refused Bash call alone marks the review not completed. The checkout uses `persist-credentials: false`. A **Denied tools** step prints which tools default mode refused: tool names only (charset-checked), and for Bash at most the first three command words, each printed only if it is a plain lowercase word (else `?`), so no token, path or `::` workflow command from model-written text reaches the public log. `show_full_output` stays off. A final **Summary comment** step always posts one fixed-text result with the job token: "N inline comment(s) above", "No high-signal issues found", or "The review did not complete … Treat this PR as not AI-reviewed". "No issues" is claimed only when the review step succeeded and the denied-tools line is exactly `no denials`; any denial reads "did not complete". No model text goes into it.
   - **The token must be the `sk-ant-oat01-…` value** that `claude setup-token` prints in the terminal after the browser step. It is not the one-time `…#…` code the browser shows. A wrong value fails as `is_error` in ~2 s with no model usage, and locally as `401 Invalid bearer token`. Check before saving: `CLAUDE_CODE_OAUTH_TOKEN='…' claude -p "reply OK" --output-format json` → `is_error: false`.
   - To use an API key instead, add `ANTHROPIC_API_KEY` and switch the workflow input to `anthropic_api_key`.
5. **gh CLI:** run `gh auth login` in your own terminal. Claude can read PRs through `gh` but can't read your token (deny-listed).

## Flow
- **Kunal's PR:** `/finish-task` → `/open-pr` → CI → Om runs `/review-pr <n>` → `gh pr review <n> --approve` (or `--request-changes`) → Om squash-merges → `python3 scripts/board.py set <ID> done`.
- **Om's PR:** `/open-pr` with Kunal as reviewer → CI → Kunal approves → Om squash-merges.
- **Before merging:** resolve every review thread, including a reviewer's *applied* suggestions. They stay open and `required_review_thread_resolution` blocks the merge (`main pull_request: fail` in the rule suite; seen on PR #6).
- **Om's merge command:** `gh pr merge <n> --squash --admin`. Plain `--squash` is refused ("base branch policy prohibits the merge") because of `merge-gate`. `--admin` only uses bypasses Om actually has, i.e. `merge-gate`; `main` has none, so approval and CI are still enforced (verified on PR #7).
- **Dependabot PR:** Om reviews and approves → Om merges. When two touch neighbouring lines, merge one, comment `@dependabot rebase` on the other, re-approve after its CI.
- Branch behind `main`? Since 2026-12-16 the checks are not strict, so a green, approved PR merges without updating. Only a **conflicted** (DIRTY) PR needs a merge from `main` (`gh api -X PUT repos/omunite215/Project_SecondLine/pulls/<n>/update-branch` or the Update button). A merge-only update keeps existing approvals, even when the reviewer does it (verified on PR #16, 2026-10-29). Never push **changes** to the other person's PR: you become the last pusher, and last-push approval means nobody can approve it.
- **Integration net (why not strict is safe enough):** each PR's CI runs on its merge commit with `main` as of its last push, and every merge to `main` re-runs CI on `main`. Main runs are never cancelled by the next merge (`cancel-in-progress` is PR-only). **Rule: don't merge while the latest `main` CI run is red.** Fix `main` first. Om's merge loop checks this before every merge.

## Milestone tags
At each gate (§5 of PLAN.md) Om tags the merge commit: `git tag -a m0 -m "M-0 gate" <sha> && git push origin m0`. Only Om can create `m*` tags, and nobody can move or delete them once pushed. Never push a throwaway `m*` tag.

## Required checks (grow with the services)
`kit` (kit-checks.yml) and, from OM-01, `lint` (pre-commit), `java` (Gradle) and `stack` (compose + DB roles) in ci.yml; `policy` (opa test, OM-10) and `console` (pnpm + Playwright, OM-21) from OM-25; `python` (uv + pytest, KG-01) via #112. `leakage` (KG-05; in ci.yml behind `changes` with an always-true output, since any path can leak). Later contracts drift. Path filtering happens inside ci.yml (`changes` job + `if: needs.changes.outputs.<job> == 'true'`), never on the trigger: a skipped job satisfies a required check, a workflow that never runs blocks it forever. The day a job exists, add its id to `main`'s `required_status_checks` in `.github/settings.json`, apply, and `make gh-check`. `test_OM_25_required_checks_are_pr_jobs` fails if a required check names a job that doesn't run on `pull_request`, which would block every merge; `test_OM_25_every_pr_job_is_a_required_check` fails the other way round, when a PR job isn't required, so it can't be red and still merge. `test_OM_25_dependabot_covers_build_files` fails if a `build.gradle.kts`, `pyproject.toml` or `package.json` lands without a Dependabot entry.

## Break-glass
Only when a merge can't wait for the other person (e.g. submission deadline, Kunal unreachable): Om adds himself as a bypass actor on `main` in the GitHub UI, merges, removes it, and adds a row below. `make gh-check` stays red until the bypass is removed.

### Break-glass log
| date | PR | why | bypass removed |
|---|---|---|---|

## Acceptance evidence (OM-25, from the ruleset log)
Read with `gh api "repos/omunite215/Project_SecondLine/rulesets/rule-suites/<id>"`. Rule suites are kept about a month, so these lines are the durable copy.

| check | rule suite | what it shows |
|---|---|---|
| Kunal's PR → Om approves → Om merges | 4800117078 (#27, a517245) | every `main` rule `pass`; only `merge-gate` bypassed (admin) |
| Om's PR → Kunal approves → Om merges | 4822524643 (#28, 3e11880) · 4823776227 (#31, baaed0d) | every `main` rule `pass`; only `merge-gate` bypassed |
| Om gets no bypass of `main` | 4799287382 (refused: required check `kit` missing) · 4785942812 (refused: unresolved conversation) | `main` rules fail → push refused although Om is admin |
| Only Om creates `m*` tags | 4775954466 (Kunal, `refs/tags/m-test`) | `gate-tags-create/creation: fail` |
| Settings match the file | `make gh-check` → `OK` (2026-11-01) | no drift |

Still to show:
- Kunal's own `gh pr merge` refused.
- Om's merge refused for **missing approval** specifically.
- A claude-review run that posts (needs this PR on `main`; the workflow runs from `main`).
- `git push origin :m0` refused, once the first real gate tag exists.
