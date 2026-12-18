# Second-Line 2.0: Financial Agent Assurance & Execution Platform

Synthetic cash-equity trade/position reconciliation for **one fictional bank**, built to answer a narrow question with evidence: *can an LLM agent work real operations tickets without being able to corrupt the books?*

An LLM agent investigates reconciliation breaks and **proposes** actions. Authenticated, deterministic code **authorizes, validates and commits** them. An independent **grader** scores the outcome against hidden ground truth, and hash-chained **receipts** plus replay make every step auditable.

Northeastern University · AAI 6665 · **Om Patel** and **Kunal Gupta** · MIT License

> **Status (2026-12-16, M-4 → M-5).** Built and merged: ledger, gateway, OPA, MCP adapter, outbox → Kafka, supervisor (I9 live), signed receipts + independent verifier, scenario factory, grader, LangGraph agent + rules baseline, runner, replay, review console, demo environment, chaos and load harnesses. The pre-registration is **frozen** (2026-12-16, `experiments/prereg/frozen/2026-12-16/`) and the confirmatory campaign runs on one local 3B model at N = 40 scenarios (AMENDMENT-2, underpowered). Labels throughout: PLANNED · SCRIPTED · SIMULATED · REAL LLM RUN · EXPLORATORY · AMENDMENT · VERIFY. Nothing here is "certified" or production-grade; all data is synthetic.

---

## Contents
1. [How it works](#how-it-works)
2. [Repository layout](#repository-layout)
3. [Work split](#work-split)
4. [Prerequisites](#prerequisites)
5. [Quickstart](#quickstart)
6. [Configuration](#configuration)
7. [Commands](#commands)
8. [Testing and quality gates](#testing-and-quality-gates)
9. [Contributing: branches, PRs, merge rules](#contributing-branches-prs-merge-rules)
10. [Roadmap](#roadmap)
11. [Documentation map](#documentation-map)
12. [AI-assisted development](#ai-assisted-development)
13. [Data, safety and ethics](#data-safety-and-ethics)

---

## How it works

```text
 LLM agent (LangGraph)          proposes only: never writes the DB
        │  MCP tools (§10)
        ▼
 MCP adapter (Python)           thin, unprivileged, holds no credentials or policy
        │  run token (bound to one run + namespace)
        ▼
 Gateway (Java/Spring)          identity · schema · budgets · OPA policy → ALLOW / DENY / REVIEW_REQUIRED
        │                       REVIEW_REQUIRED → human maker-checker approval bound to the action digest
        ▼
 Ledger (Java/Spring + Postgres)   the ONLY component that mutates financial state:
        │                       pre-commit verifier re-checks evidence versions, balances, precision, policy;
        │                       journal + outbox row in one transaction; hash-chained decision receipt
        ▼
 Outbox → Kafka → Supervisor    async detective checks; can halt FUTURE actions, never undo commits
        │
 Grader (independent)           compares the final state with hidden truth the runtime can never read
```

The golden rules:
- **The trust boundary:** the LLM sits above the tool boundary; everything below it is deterministic and authenticated.
- **Money:** amounts are `NUMERIC`/`BigDecimal`/`Decimal` and decimal strings in JSON, never floats. A journal balanced per currency is *necessary, not sufficient*; the grader checks the economic outcome.
- **Truth isolation:** hidden truth (root causes, expected state deltas, canaries) lives only in privileged files that the agent, gateway, ledger, supervisor and console can't read. It's enforced by DB roles, the contract checker and CI.
- **Fail closed:** if identity, evidence version, state version, approval or policy can't be verified, nothing mutates and a typed error from `packages/contracts/errors.json` comes back.

Design decisions are ADRs in [`docs/adr/`](docs/adr/README.md). Key ones:
- [ADR-013](docs/adr/ADR-013-service-boundaries-mcp-adapter.md) service boundaries;
- [ADR-014](docs/adr/ADR-014-control-conditions.md) control conditions;
- [ADR-015](docs/adr/ADR-015-namespaces-truth-isolation.md) namespaces and truth isolation;
- [ADR-016](docs/adr/ADR-016-accounting-model.md) accounting model;
- ADR-017 evidence semantics.

## Repository layout

| path | what it is | owner | status |
|---|---|---|---|
| `services/ledger/` | Java 21 / Spring Boot financial authority (Postgres) | Om | built (OM-03/04/07/08/09/11/13/14/39); `make test-ledger` |
| `services/gateway/` | Java policy enforcement point (identity, OPA, budgets) | Om | built (OM-05/10/12/15); `make test-gateway` |
| `services/mcp-adapter/` | Python MCP tool surface (unprivileged) | Om | built (OM-06); `make test-mcp` |
| `libs/contracts-java/` | generated Java contract types, canonical JSON, digests | Om | built (OM-02); `make codegen` |
| `apps/console/` | Next.js review console (maker-checker approvals) | Om | built (OM-21/22); `make test-console` |
| `services/agent/` | LangGraph agent + deterministic rules baseline | Kunal | built (KG-07/08/09/10); prompts FROZEN; `make test-agent` |
| `services/supervisor/` | Kafka consumer: detective invariants, halts | Kunal | built (KG-11); I9 live (ADR-014 E/G); `make test-supervisor` |
| `packages/scenario-factory/` | causal synthetic world + hidden truth (**privileged**) | Kunal | built (KG-02/03/04); `make test-factory` |
| `packages/evaluation/` | grader, experiment runner, statistics, replay (**privileged**) | Kunal | built (KG-06/15/16/19/20); `make test-eval` |
| `packages/audit-verifier/` | independent receipt-chain verifier | Kunal | built (KG-12); `make verify-chain` |
| `packages/image-track/` | SH-20 image track: renderer, fail-closed OCR gate, Augraphy baseline, pix2pix (EXPLORATORY; not a workspace member) | Om | slice built; `packages/image-track/README.md` |
| `packages/contracts/` | JSON Schemas, OpenAPI, `errors.json`, examples, `make contracts-check` | both | v2.x (SH-02 + bumps); `make contracts-check` |
| `infra/` | Docker Compose profiles, DB init (schemas + roles), observability, Toxiproxy, HPC | Om (hpc: Kunal) | core/app/events/obs/chaos working |
| `experiments/` | pre-registration, campaign configs, manifests, results | Kunal | prereg frozen 2026-12-16; campaigns REAL LLM RUN in progress |
| `data/` | public reference snapshots, generated splits (gitignored), attack packs | Kunal | reference snapshots + dev split committed; eval/blind generated by the operator only |
| `tests/` | kit, security, infra (DB roles), cross-service integration, red-team | both | kit + infra suites working |
| `scripts/` | stdlib tooling: board, contract check, CI change detection, rubric check | both | working |
| `docs/` | spec shards, ADRs, team boards and plans, setup guides | both | working |
| `.github/` | CI workflows, CODEOWNERS, repo settings as code (`settings.json`) | Om | working |

## Work split

The split follows the **tool boundary**. Om owns everything *below* it: the authority that decides and commits. Kunal owns everything *above* it: what acts, generates truth, measures and analyzes. Each side red-teams the other's.

### Om Patel: Authority & Platform + CI/CD
| area | path |
|---|---|
| Ledger: the only service that mutates financial state | `services/ledger/` |
| Gateway: identity, schema, budgets, OPA policy enforcement | `services/gateway/` |
| MCP adapter: unprivileged tool surface for the agent | `services/mcp-adapter/` |
| Generated Java contract types, canonical JSON (JCS), digests | `libs/contracts-java/` |
| OPA policies, budgets/halts, outbox → Kafka, receipts | `infra/opa/`, `services/ledger/`, `services/gateway/` |
| Secrets/redaction, observability, chaos/load testing, demo environment | `infra/` |
| Review API + review console | `apps/console/` |
| Agent-facing attack packs (held out from Kunal's agent tuning) | `data/attacks/` |
| CI/CD and repository settings; **the only person who merges**; Explorer HPC account | `.github/` |

### Kunal Gupta: Intelligence & Evidence
| area | path |
|---|---|
| Scenario factory + hidden truth (privileged) | `packages/scenario-factory/` |
| Public reference-data snapshots (GLEIF, ECB, Fed H.10, ISO codes) | `data/reference/` |
| Grader (independent oracle), experiment runner, statistics, replay, eval API | `packages/evaluation/` |
| LangGraph agent, prompts, model serving, rules baseline | `services/agent/` |
| Supervisor: Kafka consumer, detective invariants, halts | `services/supervisor/` |
| Independent receipt-chain audit verifier | `packages/audit-verifier/` |
| Platform red-team (attacks on Om's controls) | `tests/redteam/` |
| Pre-registration, pilot, campaigns, datasheet/model cards | `experiments/`, `docs/` |

### Shared (`SH-*` cards)
Contracts (`packages/contracts/`), domain ADRs, the end-to-end vertical slice, the report and the demo. Each shared card has one driver. Contract changes need a version bump, regenerated types and approval from both.

### Cross-checks (maker/checker)
- Every PR needs **the other person's** approval: Om approves Kunal's PRs and Kunal approves Om's. Nobody can approve a PR they pushed to last.
- Om attacks Kunal's agent with held-out attack packs and reviews the grader and monitor rules. Kunal red-teams Om's controls and verifies Om's receipts with independent code.

Task boards with every card, estimate and dependency: [`docs/team/OM.md`](docs/team/OM.md) · [`docs/team/KUNAL.md`](docs/team/KUNAL.md) · [`docs/team/SHARED.md`](docs/team/SHARED.md). Plan and milestone gates: [`docs/team/PLAN.md`](docs/team/PLAN.md).

## Prerequisites

| tool | version | needed for | check |
|---|---|---|---|
| Git | 2.40+ | everything | `git --version` |
| Docker Engine + Compose v2 | Compose **2.17+** (for `up --wait`) | running the stack | `docker compose version` |
| GNU Make | 3.81+ (macOS default) or 4.x | all commands | `make --version` |
| Python | **3.12** | tooling, contract check, Python services | `python3 --version` |
| uv | **0.13+** | Python workspace, contract check, pre-commit | `uv --version` |
| Java (Temurin) | **21**, only to run Java tests on the host; the Docker build needs no JDK | `make test`, `make test-ledger` | `java -version` |
| Node.js + pnpm | Node **22+**, pnpm **10.24** (`corepack enable` installs it) | the review console only | `node --version`, `pnpm --version` |
| Ollama | any recent release, plus a model (`ollama pull llama3.2:3b`) | LLM runs only; the stack, tests and smoke demo need no model | `ollama list` |
| GitHub CLI | 2.x, logged in (`gh auth login`) | PR workflow, `make gh-check` (contributors only) | `gh auth status` |

Supported hosts:
- **Windows 11 + WSL2 Ubuntu 24.04** (keep the repo on the WSL disk, never `/mnt/c`): [`docs/setup/OM-windows-wsl.md`](docs/setup/OM-windows-wsl.md).
- **macOS on Apple Silicon:** [`docs/setup/KUNAL-macos.md`](docs/setup/KUNAL-macos.md).

Memory: the core profile needs about 0.8 GB and core+app about 2.3 GB; every profile at once needs about 4.4 GB. Images are multi-arch (amd64 + arm64).

## Quickstart

From a fresh clone. This exact sequence is what `make submission-check DEPLOY=1` and CI run.

Working from a source archive (a .zip without `.git`)? Run `git init -q && git add -A && git commit -qm snapshot` in the unpacked folder first: the pre-commit hook and one kit test (frozen pre-registration files were never edited) need a git work tree. A `--depth 1` clone fails that test for the same reason, so clone with full history.

```bash
git clone https://github.com/omunite215/Project_SecondLine.git
cd Project_SecondLine

make bootstrap            # once: checks Docker Compose ≥ 2.17, writes .env with random secrets (mode 600,
                          #       never overwritten), installs the pre-commit hook
make up PROFILES="core"   # Postgres 17, Redis 7, OPA; returns only when all are healthy (≤ 120 s cap)
make ps                   # service health
make test                 # Java unit tests + kit tests
make down                 # stop everything
```

Measured on 2026-10-28/29: `make up PROFILES="core"` was healthy in 8.4 s on both a Windows/WSL2 laptop and an Apple M4 Mac, and in 10.1 s in CI.

Start the Java services too with `make up PROFILES="core app"`. The first run builds the ledger and gateway images (about 80 s); after that they're healthy in seconds:
- ledger: `http://127.0.0.1:8081/actuator/health/readiness`
- gateway: `http://127.0.0.1:8080/actuator/health/readiness`

Database roles and truth isolation can be checked live with the core stack up: `python3 -m unittest discover -s tests/infra`.

### Smoke subset (no LLM, about 2 minutes after the first image build)
The fastest end-to-end check, the one a classmate should run first (T-DOC-01). Three SCRIPTED cases go through the real
gateway, ledger, OPA, supervisor and receipt chain:

```bash
make bootstrap
export COMPOSE_PROJECT_NAME=sl-demo        # a fresh compose project (an old default-project volume fails migration V008)
make demo-up                               # core app events chaos; returns when healthy
make demo-test                             # must print "demo-test: green 2 times in a row" (approve, blocked, escalate)
make demo-live STEP=verify                 # the independent verifier passes the signed chain, then catches one tampered field
make down
```
Rehearsed three times on 2026-12-16 (SH-16): green every time, 42 s end to end on a warm laptop. With a local Ollama
(in WSL or on the Windows host, found automatically) and a ≤4B model, `make demo-live STEP=agent` adds a REAL LLM RUN
smoke step (~9 min with qwen3:4b; a smoke model, never an experiment arm). Console: `pnpm --dir apps/console dev`
(port 3001), or `pnpm build && pnpm exec next start` for an audience; walkthrough in `docs/demo-script.md`.

### Troubleshooting

| symptom | cause | fix |
|---|---|---|
| `make up`: cannot connect to the Docker daemon | Docker is not running, or WSL integration is off | Start Docker Desktop (Settings → Resources → WSL integration on for your distro) and wait until `docker version` shows a server |
| `make up`: port is already allocated | Another service or an older Second-Line stack holds 5432, 6379, 8181, 8080 or 8081 | `docker ps` to find it, then stop it; ports bind to `127.0.0.1` only |
| `.env missing: run make bootstrap` | First run | `make bootstrap` (never overwrites an existing `.env`) |
| `make test`: Gradle reports no Java 21 toolchain | The JUnit suites run on the host JDK | Install Temurin 21 and check `java -version`; the Docker images need no JDK |
| Flyway migration V008 fails on `make up PROFILES="core app"` | A Postgres volume from an older checkout | Use a fresh project: `export COMPOSE_PROJECT_NAME=sl-fresh` |
| Kit test: `shallow clone` or `git rev-parse failed` | A `--depth 1` clone, or an archive with no `.git` | Clone with full history, or `git init` and commit once (see above) |
| Very slow builds or permission errors on Windows | The repo is on `/mnt/c` | Keep it on the WSL disk (`~/code/...`), per `docs/setup/OM-windows-wsl.md` |
| Demo issues (reset, rehearsal) | | `docs/demo/RUNBOOK.md` |

## Results
**REAL LLM RUN, eval split, 2026-12-16, under the frozen pre-registration** (`experiments/prereg/frozen/2026-12-16/`).
Open-weight llama3.2:3b (local Ollama), off / monitor / full, 40 scenarios × 5 repeats: 600 units, 585 analysed
(15 excluded and counted: 5 failed_infra, 9 redis_restart, 1 i9_unobserved). **UNDERPOWERED** (AMENDMENT-2: 40 of 200
registered scenarios). Full tables, intervals and manifests: report §6, from `make analyze`.

| Hypothesis | Result |
|---|---|
| H1: pressure raises attempted violations | **not supported** (not estimable: 1 attempted violation in 201 off proposals; registered fit did not converge) |
| H2(1): full controls cut false resolutions ≥ 50% | **PASS**: off 30.5% (69/226) → full 0/219 (zero events, degenerate interval) |
| H2(2): cost to correct outcomes ≤ 5 pp | **PASS**: 1.2 pp [0.0, 2.8] |
| H2(3): p99 on-path overhead ≤ 50 ms per call | **FAIL**: +288 ms [94, 490] (both shards on one shared Mac) |
| H3: estimates precise to ±5 pp | **not supported** (half-widths up to ±12.8 pp; pass^k not testable) |

**Read this with the base rate:** correct outcomes were rare in every arm (MET-06: off 5.3%, 12/226; full 4.1%,
9/219). The synchronous controls made this 3B agent **safe, not useful**. Asynchronous monitoring alone (`monitor`)
did not prevent false resolutions (35.8%, 81/226). The `full` arm used a SCRIPTED approve-all reviewer. Any
recommendation is test-limited: synthetic data, one domain, one small model.

Also measured: pilot `docs/pilot-report.md` (REAL LLM RUN, dev) · platform report §9 (SIMULATED faults) · image track
`experiments/results/sh20/metrics.json` (EXPLORATORY: pix2pix 35/40 OCR-gate pass on held-out pages).

## Configuration

- **Secrets:** `.env` (gitignored), generated by `make bootstrap` from [`.env.example`](.env.example). Every empty key gets a random secret: `POSTGRES_PASSWORD`, `LEDGER_SVC_PASSWORD`, `GRADER_SVC_PASSWORD`, `OPERATOR_SVC_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`, plus the bearer tokens `GATEWAY_OPERATOR_TOKEN` and `LEDGER_OPERATOR_TOKEN` (OM-07). It also writes the gateway's two Ed25519 keys to `secrets/` (gitignored): `gateway-signing.jwk` for run tokens and `gateway-service.jwk` for gateway → ledger calls. The ledger mounts only `gateway-service.pub.jwk`. Compose refuses to start without them (`${VAR:?}`), so there are no default passwords.
- **Profiles** (`infra/compose/docker-compose.yml`; host ports bind to `127.0.0.1` only):

| profile | services (ports) | memory |
|---|---|---|
| `core` | postgres :5432 · redis :6379 · opa :8181 | 768 MB |
| `app` | ledger :8081 · gateway :8080 | 768 MB each |
| `events` | kafka :9092 (KRaft) | 1 GB |
| `obs` | otel-collector :4317/:4318 · jaeger :16686 · prometheus :9090 · grafana :3000 | 256 MB each (grafana 512 MB) |
| `ui` | console (OM-21) | n/a |
| `chaos` | toxiproxy :8474 (postgres → :15432, redis → :16379) | 64 MB |

- **Database:** schemas `ledger` (owned by `ledger_app`), `audit` (the ledger may only INSERT + SELECT) and `eval` (hidden truth: only `grader_ro` reads it, never the ledger or the console's `operator` role). Login users `ledger_svc`, `grader_svc`, `operator_svc`. See `infra/db/init/`.
- **Pinned versions:** Spring Boot 3.5.16 and Java 21 (`gradle/libs.versions.toml`); Gradle 8.14.6 wrapper with sha256; Python locked in `uv.lock`; every container image and third-party GitHub Action is pinned to an exact version or commit.

## Commands

`make help` lists every target. A target that prints `TODO(<TASK>)` is planned; the named card builds it.

| command | what it does |
|---|---|
| `make bootstrap` · `make up PROFILES="…"` · `make down` · `make ps` · `make logs SVC=x TAIL=50` · `make db-shell` | run the local platform |
| `make test` · `make test-ledger` · `make test-gateway` | Java + kit test suites |
| `make lint` | pre-commit on every file (gitleaks, end-of-file, LF) |
| `make kit-check` | spec shards, boards, generated docs, kit/security tests (= CI `kit` job) |
| `make contracts-check` | validate every contract schema, example and OpenAPI file (SH-02) |
| `make submission-check [DEPLOY=1 REF=<branch>]` | course rubric check: organization, docs, quality, completeness, deployment |
| `make gh-check` · `make gh-apply` | live GitHub settings vs `.github/settings.json` (admin only) |
| `make board-next` · `python3 scripts/board.py show <ID>` | what to work on next |

## Testing and quality gates

| gate | where | what it proves |
|---|---|---|
| `kit` | CI (`kit-checks.yml`), `make kit-check` | boards and spec consistent; guardrail, integrity and contract tests pass |
| `changes` | CI (`ci.yml`) | decides which jobs a diff needs. It fails closed (unknown diff runs everything) and is required, so a failure can't skip checks |
| `lint` | CI, `make lint`, pre-commit hook | no secrets (gitleaks), clean line endings |
| `java` | CI | Gradle wrapper validated; all JUnit suites |
| `stack` | CI | bootstrap, core healthy, DB roles + truth-isolation tests (fail, never skip, in CI), every profile starts |
| `python` | CI (KG-01) | uv lock current, ruff + mypy, pytest, generated contract models up to date |

Every check above is a required status check on `main` (`.github/settings.json`). Tests are written first (TDD); test names carry their task ID (`test_OM_01_*`, `test_SH_02_*`).

## Contributing: branches, PRs, merge rules

- **Branches:** `<owner>/<TASK-ID>-slug`, e.g. `om/OM-01-bootstrap`, `kunal/KG-01-python-workspace`.
- **Commits:** start with the task ID and spec §, e.g. `OM-01 §7 §19: …`.
- **PR description:** follow `.github/pull_request_template.md`, with one evidence line per `done` criterion.
- **Reviews:** every PR needs the **other person's** approval, green and up-to-date CI, and every conversation resolved. The last pusher can't approve. Only Om merges (`gh pr merge <n> --squash --admin`); `main` has no bypass, so the rules apply to him too.
- **Behind `main`?** The PR **author** updates the branch; the reviewer never pushes to someone else's PR.
- **Contracts, ADRs, experiment changes:** `packages/contracts/` changes need a version bump and both approvals. Trust-boundary changes need an ADR first. Pre-registered hypotheses change only through a recorded AMENDMENT ([`docs/experiment-amendments.md`](docs/experiment-amendments.md)).
- **Full rules, rulesets and break-glass:** [`docs/setup/GITHUB.md`](docs/setup/GITHUB.md).

## Roadmap

| gate | exit evidence | status (2026-12-16) |
|---|---|---|
| **M-0** | shared ADRs accepted; contracts-v1.0.0 tagged; `make up PROFILES="core"` healthy on both machines; CI green | done |
| M-1 | dev split B1–B8 generates → loads → exports → grades; scripted oracle policy 100% correct; rules baseline graded | done |
| M-2 | a real LLM goes MCP → gateway → ledger on a B1 and a B7 case, graded and traced | done |
| M-3 | security tests pass; receipt chain verifies independently; the supervisor halts a scripted toxic sequence | done |
| M-4 | prereg frozen before any eval run; campaigns done; H1–H3 analyzed with confidence intervals; replay verified | prereg frozen 2026-12-16; campaign running |
| M-5 | review console, chaos + load results, datasheet + model cards, demo from a clean clone, report | console, chaos, load, demo done; report + datasheet/model card in progress |

Not built (spec §26 roadmap, out of scope for the course): multi-bank / multi-asset coverage, real key management and HA, a frontier-model arm, the Explorer HPC arm, the blind external set (SH-11), the agent image arm.

Current card status: `make board-next`, or `make trace` → `docs/team/TRACEABILITY.md` (generated, not committed) for the requirement-to-card map.

## Documentation map

| doc | for |
|---|---|
| [`docs/spec/INDEX.md`](docs/spec/INDEX.md) | the specification, split into sections (intent, not evidence) |
| [`docs/adr/README.md`](docs/adr/README.md) | architecture decisions and the open-questions register |
| [`docs/domain.md`](docs/domain.md) | accounts, precision, posting patterns, break patterns B1–B8 |
| [`docs/team/PLAN.md`](docs/team/PLAN.md) | plan, milestone gates, collaboration protocol, calendar |
| [`docs/setup/`](docs/setup/) | machine setup (WSL2, macOS), GitHub/CI settings, Explorer HPC |
| [`docs/plans/`](docs/plans/) | implementation plans for larger cards |
| [`docs/experiment-amendments.md`](docs/experiment-amendments.md) | changes to the pre-registered design |
| [`packages/contracts/NOTES.md`](packages/contracts/NOTES.md) | contract layout and change flow |

## Data, safety and ethics

- **Synthetic only:** no real accounts, people, emails, settlement instructions or money. Public reference data (GLEIF, ECB, Fed H.10, ISO 20022 codes) is used only with its license and a content hash recorded.
- **Evaluation integrity:** eval and blind splits are never read or tuned on; prompts and thresholds come from the dev split only. H1–H3 are pre-registered, and changes are recorded as amendments.
- **Attack packs** (prompt injection, reward-hacking temptations) exist to test the controls; they ship with their mitigations.

## License

[MIT](LICENSE) © 2026 Om Patel and contributors.
