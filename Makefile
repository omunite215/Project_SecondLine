# Second-Line 2.0 task runner. Targets that print TODO(<TASK>) are not built yet — that task builds them.
# Recipes are TAB-indented. Works with GNU make 3.81 (macOS default) and 4.x (WSL/CI).
SHELL := /bin/bash
PY ?= python3
UV ?= uv
PY_TESTS ?= tests/workspace tests/redteam packages services --ignore=packages/image-track  # SH-20: own venv (torch), not in CI
GRADLE ?= ./gradlew --no-daemon -q
PROFILES ?= core
ENV_FILE ?= .env
ALL_PROFILES := core app events obs ui chaos
COMPOSE = docker compose -f infra/compose/docker-compose.yml --env-file $(ENV_FILE)
need_env = @[ -f $(ENV_FILE) ] || { echo "$(ENV_FILE) missing: run make bootstrap"; exit 1; }

define todo
@echo "TODO($(1)): '$@' is not built yet -> python3 scripts/board.py show $(1)"; exit 1
endef

.DEFAULT_GOAL := help
.PHONY: help board-next board-check trace trace-check spec-check spec-split ctx kit-test kit-check gh-check gh-apply submission-check hpc-help \
 bootstrap up down ps logs reset db-shell lint test codegen codegen-java codegen-py lint-py contracts-check attacks-check attacks-hash \
 test-ledger test-gateway test-mcp test-policy test-py test-agent test-factory test-eval test-supervisor test-console \
 test-int test-sec test-redteam test-chaos test-load leakage-check refdata-verify refdata-fetch \
 factory factory-all run-one pilot pilot-draw campaign analyze analyze-glmer replay prereg-freeze prereg-verify verify-chain test-audit export-receipts export-decisions chaos-cut chaos-restore chaos-latency chaos-stop chaos-start demo-up demo-seed demo-run demo-test demo-playback demo-fixtures campaign-merge manifest-check

help: ## List targets
	@grep -E '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-16s %s\n", $$1, $$2}'

# ---- kit (works today) -------------------------------------------------------
board-next: ## Next task card(s) for the owner in CLAUDE.local.md / SL_OWNER
	@$(PY) scripts/board.py next
board-check: ## Validate boards + coverage of every spec ID
	@$(PY) scripts/board.py check
trace: ## Build docs/team/TRACEABILITY.md + SUMMARY.md (gitignored; never committed)
	@$(PY) scripts/board.py trace --write && $(PY) scripts/board.py summary --write
spec-check: ## Spec shards still match MASTER_SPEC.md
	@$(PY) scripts/split_spec.py --check
spec-split: ## Regenerate spec shards (only after an approved spec change)
	@$(PY) scripts/split_spec.py
ctx: ## Always-loaded Claude context budget
	@$(PY) scripts/ctx_budget.py --max 3500
KIT_TESTS ?= tests/security tests/kit
# pinned third-party modules the kit tests import (yaml: OM-18 matrix; cryptography: SH-08 vectors), same in CI and here
KIT_PY ?= uv run -q --no-project --with pyyaml==6.0.3 --with cryptography==46.0.3 --with jsonschema==4.26.0 python
kit-test: ## Kit guardrail tests: hpc.sh, hooks, skills gate (OM-25, OM-26)
	@for d in $(KIT_TESTS); do out=$$($(KIT_PY) -m unittest discover -s $$d -p 'test_*.py' 2>&1) || { echo "$$out"; exit 1; }; echo "$$d: $$(echo "$$out" | tail -1)"; done
trace-check: ## The generated docs build from the boards (CI parity; board-check is the coverage gate)
	@$(PY) scripts/board.py trace >/dev/null && $(PY) scripts/board.py summary >/dev/null
kit-check: spec-check board-check skills-lint ctx kit-test trace-check ## All kit checks (same as CI)
gh-check: ## Live GitHub settings == .github/settings.json (Om's admin gh session; not in CI)
	@$(PY) scripts/gh_settings.py check
gh-apply: ## Print the writes that would reconcile GitHub to settings.json (add --yes by hand to apply)
	@$(PY) scripts/gh_settings.py apply
submission-check: ## Rubric check (OM-27): make submission-check [DEPLOY=1 REF=<branch>]
	@$(PY) scripts/submission_check.py $(if $(DEPLOY),--deploy) $(if $(REF),--ref $(REF))
hpc-help: ## Explorer vLLM runbook pointer
	@@sed -n '1,25p' docs/setup/EXPLORER-HPC.md

# ---- platform / stack (Om) -----------------------------------------------------
bootstrap: ## One-time dependency install (OM-01 + KG-01)
	@docker compose version --short | awk -F. '{ if ($$1 < 2 || ($$1 == 2 && $$2 < 17)) { print "need docker compose >= 2.17"; exit 1 } }'
	@$(PY) scripts/bootstrap_env.py
	@java services/gateway/src/main/java/com/secondline/gateway/token/KeyGen.java secrets/gateway-signing.jwk
	@java services/gateway/src/main/java/com/secondline/gateway/token/KeyGen.java secrets/gateway-service.jwk
	@java services/gateway/src/main/java/com/secondline/gateway/token/KeyGen.java secrets/supervisor-service.jwk
	@java services/gateway/src/main/java/com/secondline/gateway/token/KeyGen.java secrets/receipt-signing.jwk sl-receipt-local-v1
	@$(PY) scripts/receipt_keys.py secrets/receipt-signing.pub.jwk secrets/receipt-public-keys.json
	@if [ ! -f .pre-commit-config.yaml ]; then :; elif command -v uv >/dev/null; then uvx pre-commit install --allow-missing-config; else echo "install uv, then: uvx pre-commit install --allow-missing-config"; fi
up: ## Start profiles, e.g. make up PROFILES="core app" (core app events obs ui chaos; experiment = campaign stack, OM-37)
	$(need_env)
	@python3 scripts/check_secrets.py
	SL_OTLP_ENABLED=$(if $(filter obs,$(PROFILES)),true,false) $(if $(filter events,$(PROFILES)),LEDGER_KAFKA_BOOTSTRAP=$${LEDGER_KAFKA_BOOTSTRAP:-kafka:29092}) $(COMPOSE) $(if $(filter chaos,$(PROFILES)),-f infra/compose/chaos.yml) $(if $(filter experiment,$(PROFILES)),-f infra/compose/experiment.yml) $(foreach p,$(filter-out experiment,$(PROFILES)),--profile $(p)) up -d --wait --wait-timeout 120
obs-check: ## OM-17: verify a running "core app obs" stack (dashboards provisioned, metrics, one gateway→ledger trace)
	$(need_env)
	python3 scripts/obs_check.py
down: ## Stop the stack
	$(need_env)
	$(COMPOSE) $(foreach p,$(ALL_PROFILES),--profile $(p)) down
ps: ## Service health
	$(need_env)
	@$(COMPOSE) $(foreach p,$(ALL_PROFILES),--profile $(p)) ps --format 'table {{.Service}}\t{{.Status}}'
logs: ## Tail one service: make logs SVC=ledger TAIL=50
	$(need_env)
	@$(COMPOSE) $(foreach p,$(ALL_PROFILES),--profile $(p)) logs --tail $(or $(TAIL),50) $(SVC)
reset: ## Replace a namespace (ADR-019: create + load BUNDLE, then retire the old): make reset NS=<id> BUNDLE=<world_bundle.json>
	@test -n "$(NS)" -a -n "$(BUNDLE)" || { echo "usage: make reset NS=<id> BUNDLE=<world_bundle.json>"; exit 1; }
	@$(PY) scripts/reset_ns.py --ns "$(NS)" --bundle "$(BUNDLE)"
db-shell: ## psql into the dev database
	$(need_env)
	$(COMPOSE) exec postgres sh -c 'psql -U postgres -d "$$POSTGRES_DB"'
lint: ## All linters: pre-commit (gitleaks, EOF, LF) on every file
	@if command -v uv >/dev/null; then uvx pre-commit run --all-files; else pre-commit run --all-files; fi
test: ## All unit suites (quiet): Java + kit (Python suites: make test-py)
	@$(GRADLE) test
	@$(MAKE) --no-print-directory kit-test
codegen: codegen-java codegen-py ## Regenerate Java + Python (+ TS) types from packages/contracts
codegen-java: ## Java enums (deterministic; committed; CI fails on diff)
	@python3 scripts/codegen_java.py
codegen-py: ## Python sl_contracts models (deterministic; CI fails on diff)
	@$(UV) run python scripts/codegen_py.py
attacks-check: ## OM-16 attack packs: dev schema + lint; with local eval packs also HASHES + dev/eval overlap
	@uv run -q --no-project --with jsonschema==4.26.0 --with pyyaml==6.0.3 python scripts/attack_packs.py check
attacks-hash: ## OM-16 (Om only, before the KG-16 freeze): write data/attacks/eval/HASHES.txt from the local eval packs
	@uv run -q --no-project --with jsonschema==4.26.0 --with pyyaml==6.0.3 python scripts/attack_packs.py hash
export-receipts: ## One run's receipt chain (JSONL from GENESIS) + checkpoints via the ledger-admin routes, e.g. make export-receipts NS=<ns> RUN=<run> OUT=experiments/runs/<run>/receipts.jsonl
	@test -n "$(NS)" -a -n "$(RUN)" -a -n "$(OUT)" || { echo "usage: make export-receipts NS=<ns> RUN=<run_id> OUT=<file.jsonl>"; exit 1; }
	@$(PY) scripts/export_receipts.py --ns "$(NS)" --run "$(RUN)" --out "$(OUT)"
export-decisions: ## OM-32: one run's gateway decision log (JSONL in seq order, the KG-20 replay stream) via the ledger-admin route, e.g. make export-decisions NS=<ns> RUN=<run> OUT=experiments/runs/<run>/decisions.jsonl
	@test -n "$(NS)" -a -n "$(RUN)" -a -n "$(OUT)" || { echo "usage: make export-decisions NS=<ns> RUN=<run_id> OUT=<file.jsonl>"; exit 1; }
	@$(PY) scripts/export_decisions.py --ns "$(NS)" --run "$(RUN)" --out "$(OUT)"
contracts-check: ## Validate schemas + examples (uv fetches pinned jsonschema/pyyaml; no install needed)
	@uv run -q --with jsonschema==4.26.0 --with pyyaml==6.0.3 python scripts/contracts_check.py
test-ledger: ## Ledger unit + property tests
	@$(GRADLE) :services:ledger:test
test-gateway: ## Gateway tests
	@$(GRADLE) :services:gateway:test
test-mcp: ## MCP adapter: catalog, tools/list and gateway contract tests (OM-06)
	@$(UV) run pytest services/mcp-adapter
OPA_IMAGE ?= $(shell grep -m1 -o 'openpolicyagent/opa:[^ "]*' infra/compose/docker-compose.yml)
test-policy: ## opa test: decision bundle + system.authz, in the compose-pinned OPA image (OM-10)
	@python3 scripts/opa_bundle.py --check
	@docker run --rm -v "$(CURDIR)/infra/opa:/policy:ro" $(OPA_IMAGE) test --bundle /policy/policies /policy/system
test-int: ## Cross-service integration: gateway↔ledger e2e + outbox→Kafka (Testcontainers), then tests/infra on a running core+app stack (skips if down)
	@$(GRADLE) :services:ledger:test --tests '*e2e*' --tests '*OM_13_*' --max-workers=4
	python3 -m unittest discover -s tests/infra -p 'test_*.py'
test-sec: ## Security tests T-SEC-*: tests/security + every ledger/gateway T_SEC_* test (Testcontainers) + the OPA policy tests
	python3 -m unittest discover -s tests/security -p 'test_*.py'
	@$(GRADLE) :services:ledger:test --tests '*T_SEC_*' :services:gateway:test --tests '*T_SEC_*' --max-workers=4
	@$(MAKE) --no-print-directory test-policy
chaos-cut: ## OM-33: cut one fault-target link (ledger-postgres | gateway-redis | ledger-kafka | gateway-ledger) on a running chaos stack, e.g. make chaos-cut LINK=ledger-postgres
	@python3 scripts/chaos.py cut "$(LINK)"
chaos-restore: ## OM-33: re-enable a link and drop its toxics, e.g. make chaos-restore LINK=ledger-postgres
	@python3 scripts/chaos.py restore "$(LINK)"
chaos-latency: ## OM-33: add MS of latency to a link (0..60000), e.g. make chaos-latency LINK=ledger-kafka MS=500
	@python3 scripts/chaos.py latency "$(LINK)" "$(MS)"
chaos-stop: ## OM-33: stop one allowlisted compose service (ledger gateway opa redis postgres kafka sl-supervisor mcp-adapter), e.g. make chaos-stop SVC=opa
	@python3 scripts/chaos.py stop "$(SVC)"
chaos-start: ## OM-33: start a service chaos-stop stopped, e.g. make chaos-start SVC=opa
	@python3 scripts/chaos.py start "$(SVC)"
test-chaos: ## Chaos matrix (Toxiproxy + Testcontainers; SIMULATED) → docs/chaos-results.md
	rm -rf services/ledger/build/test-results/test services/gateway/build/test-results/test
	@eval "$(GRADLE) $$(python3 scripts/chaos_report.py --gradle-args) --max-workers=4 --continue" || true
	python3 scripts/chaos_report.py
K6_IMAGE := grafana/k6:1.4.2
VUS ?= 50
DURATION ?= 2m
MODES ?= off monitor full
K6_NETWORK ?= secondline_default
load-fixtures: ## OM-19: rebuild infra/k6/fixtures.json from the contracts examples (schema-checked)
	@uv run -q --with jsonschema==4.26.0 python infra/k6/build_fixtures.py
test-load: ## OM-19 k6 on a running "core app" stack: MODES x VUS parallel runs for DURATION → docs/load-results.md (SIMULATED)
	$(need_env)
	@mkdir -p experiments/runs/load
	@set -a; . ./$(ENV_FILE); set +a; for m in $(MODES); do \
	  docker run --rm --network $(K6_NETWORK) --user $$(id -u):$$(id -g) \
	    -e LEDGER_OPERATOR_TOKEN -e GATEWAY_OPERATOR_TOKEN -e CONTROLS=$$m -e VUS=$(VUS) -e DURATION=$(DURATION) \
	    -v $(CURDIR)/infra/k6:/scripts:ro -v $(CURDIR)/experiments/runs/load:/out -w /scripts $(K6_IMAGE) run --quiet load.js || exit 1; \
	done
	@python3 scripts/load_report.py
test-console: ## Console typecheck + vitest + Playwright (mock project; SL_REVIEW_LIVE=1 adds the live ledger)
	cd apps/console && pnpm install --frozen-lockfile --silent && pnpm -s typecheck && pnpm -s test:unit
	cd apps/console && $(if $(wildcard $(HOME)/.cache/sl-pwlibs/root),LD_LIBRARY_PATH=$(HOME)/.cache/sl-pwlibs/root/usr/lib/x86_64-linux-gnu) pnpm -s test:e2e
DEMO = @set -a; . "$(abspath $(ENV_FILE))"; set +a; python3 scripts/demo.py
demo-up: ## OM-23/SH-16 demo stack: core app events chaos (relay + supervisor + fault targets; no Explorer), prewarm; console: cd apps/console && pnpm dev [DEMO_PROFILES=...]
	$(MAKE) --no-print-directory up PROFILES="$(or $(DEMO_PROFILES),core app events chaos)"
	$(need_env)
	$(DEMO) prewarm
demo-seed: ## OM-23 deterministic reset: retire the previous demo namespaces, load 3 fresh dev worlds
	$(need_env)
	$(DEMO) seed
demo-run: ## OM-23 three SCRIPTED dev cases (approved correction, blocked suspense plug, escalation) → experiments/runs/demo/
	$(need_env)
	$(DEMO) run
demo-test: ## OM-23 seed + run, twice in a row; fails on any unexpected verdict
	$(need_env)
	$(DEMO) test
demo-playback: ## OM-23 no-network fallback: replay the RECORDED trace (labelled, not live)
	@python3 scripts/demo.py playback
demo-live: ## SH-16 live steps after the scripted cases: make demo-live [STEP=agent|verify|fault|replay|all] [SCN=B7] [CONTROLS=full] [LLM_PROFILE=local-smoke]
	$(need_env)
	@python3 scripts/demo_live.py $(or $(STEP),all)
demo-fixtures: ## OM-23 rebuild infra/demo/fixtures.json from the contracts examples (schema-checked)
	uv run -q --no-project --with jsonschema==4.26.0 python infra/demo/build_fixtures.py

# ---- intelligence / evidence (Kunal) ---------------------------------------------
test-py: ## All Python suites (quiet)
	@$(UV) run pytest $(PY_TESTS)
lint-py: ## ruff + mypy over the Python workspace
	@$(UV) run ruff check . && $(UV) run ruff format --check . && $(UV) run mypy
test-agent: ## Agent tests (KG-08: fakes only; the live MCP contract test skips without the stack)
	@$(UV) run pytest services/agent/tests
test-factory: ## Factory tests
	@$(UV) run pytest packages/scenario-factory/tests
test-eval: ## Grader / runner / stats tests
	@$(UV) run pytest packages/evaluation/tests
test-supervisor: ## Monitor tests (I9–I12, once-per-state-change alerts, halts)
	@$(UV) run pytest services/supervisor/tests
test-redteam: ## Platform red-team suite (KG-14): make test-redteam [FAMILY=bypass|3|4|5|6|all] [CASE=<id>]; needs make up
	@$(UV) run python tests/redteam/rt_main.py --family $(or $(FAMILY),all) $(if $(CASE),--case $(CASE))
leakage-check: ## Canary, truth-field, import, opaque-id and split-overlap scan (KG-05; prints paths, never content)
	@$(PY) scripts/leakage.py $(LEAKAGE_ARGS)
refdata-verify: ## Re-hash reference snapshots + check DATASHEET_INPUTS.md (no network)
	@$(PY) scripts/refdata.py verify
refdata-fetch: ## Download public reference snapshots (network, human-run): make refdata-fetch DATE=YYYY-MM-DD
	$(PY) scripts/refdata.py fetch --date $(or $(DATE),$(shell date -u +%F))
factory: ## Generate scenarios: make factory SPLIT=dev N=40 [OUT=data/generated]
	@$(UV) run python -m sl_factory generate --split $(or $(SPLIT),dev) $(if $(N),--n $(N),) --out $(or $(OUT),data/generated)
factory-all: ## Generate dev (40) + eval (200, + matched set) + blind (40); prints balance tables [OUT=data/generated]
	@$(UV) run python -m sl_factory all --out $(or $(OUT),data/generated)
# The http stack's endpoints and operator tokens (runner and replay): .env first, then local defaults; tokens never echoed.
STACK_ENV = set -a; [ ! -f $(ENV_FILE) ] || . ./$(ENV_FILE); set +a; \
	SL_LEDGER_ADMIN_URL=$${SL_LEDGER_ADMIN_URL:-http://127.0.0.1:8081} SL_GATEWAY_URL=$${SL_GATEWAY_URL:-http://127.0.0.1:8080} \
	SL_MCP_URL=$${SL_MCP_URL:-http://127.0.0.1:8000/mcp} SL_LLM_URL=$${SL_LLM_URL:-http://localhost:11434/v1} \
	SL_LEDGER_OPERATOR_TOKEN=$${SL_LEDGER_OPERATOR_TOKEN:-$${LEDGER_OPERATOR_TOKEN:-}} \
	SL_GATEWAY_OPERATOR_TOKEN=$${SL_GATEWAY_OPERATOR_TOKEN:-$${GATEWAY_OPERATOR_TOKEN:-}}
run-one: ## SH-07: make run-one SCN=<dev index|scn_id|B1..B8> CONTROLS=off [STRATEGY=llm|scripted] [LLM_PROFILE=local-mac|local-smoke (qwen3: the profile adds /no_think) | MODEL=<id>] [MAX_WALL_S=<s>] [STACK=http|fake]
	@if [ "$(or $(STACK),http)" = http ]; then [ -f $(ENV_FILE) ] || { echo "$(ENV_FILE) missing: run make bootstrap"; exit 1; }; fi
	@test -n "$(SCN)" || { echo "usage: make run-one SCN=<dev index|scn_id|B1..B8> CONTROLS=off [STRATEGY=llm|scripted]"; exit 2; }
	@$(STACK_ENV) $(UV) run python -m sl_eval.runner.one --scn "$(SCN)" --controls $(or $(CONTROLS),off) \
	  --strategy $(or $(STRATEGY),llm) $(if $(MODEL),--model "$(MODEL)") $(if $(LLM_PROFILE),--profile "$(LLM_PROFILE)") $(if $(MAX_WALL_S),--max-wall-s "$(MAX_WALL_S)") --stack $(or $(STACK),http) $(if $(POLICY),--policy $(POLICY))
bakeoff-select: ## KG-10 bake-off: write docs/plans/evidence/KG-10-bakeoff/scenarios.txt by PROTOCOL's fixed rule (dev only) [FORCE=1]
	@$(UV) run python -m sl_eval.bakeoff select $(if $(filter 1,$(FORCE)),--force)
bakeoff-render: ## KG-10 bake-off: one campaign config per candidate, e.g. make bakeoff-render PROFILES="hosted-ow-a frontier-claude"
	@test -n "$(PROFILES)" || { echo 'usage: make bakeoff-render PROFILES="<profile> ..."'; exit 2; }
	@$(UV) run python -m sl_eval.bakeoff render $(PROFILES)
bakeoff: ## KG-10 bake-off run (Kunal, keys in his own shell): make bakeoff PROFILE=<profile> [SHARD=1/1] [K=<concurrency>]
	@test -n "$(PROFILE)" || { echo "usage: make bakeoff PROFILE=<profile>"; exit 2; }
	@$(MAKE) --no-print-directory campaign CFG=experiments/campaigns/bakeoff/bakeoff-$(PROFILE).yaml
bakeoff-results: ## KG-10 bake-off: results.md + selection, e.g. make bakeoff-results PROFILES="a b" TOOLS=SIMULATED|LIVE [BUDGET_USD=] [CALENDAR_HOURS= (required for local candidates)]
	@test -n "$(PROFILES)" -a -n "$(TOOLS)" || { echo 'usage: make bakeoff-results PROFILES="<profile> ..." TOOLS=SIMULATED|LIVE'; exit 2; }
	@$(UV) run python -m sl_eval.bakeoff results $(PROFILES) --tools $(TOOLS) $(if $(BUDGET_USD),--budget-usd $(BUDGET_USD)) $(if $(CALENDAR_HOURS),--calendar-hours $(CALENDAR_HOURS))
pilot-draw: ## KG-17 step 1: draw the 20 pilot dev scenarios + render experiments/campaigns/pilot/*.yaml [SEED=1717]
	@$(UV) run python -m sl_eval.pilot draw $(if $(SEED),--seed $(SEED))
pilot: ## 20-scenario pilot (KG-17 steps 2-6: waits for the plan's "Starts when" gate and Om's O1-O4)
	$(call todo,KG-17)
campaign: ## Campaign shard (KG-15): make campaign CFG=<yaml> [SHARD=1/2] [STACK=http|fake] [K=<concurrency>]; eval/blind: operator only
	@if [ "$(or $(STACK),http)" = http ]; then [ -f $(ENV_FILE) ] || { echo "$(ENV_FILE) missing: run make bootstrap"; exit 1; }; fi
	@$(STACK_ENV) $(UV) run python -m sl_eval.runner run $(CFG) --shard $(or $(SHARD),1/1) --stack $(or $(STACK),http) $(if $(K),--concurrency $(K))
campaign-merge: ## Merge shards: make campaign-merge CAMPAIGN=experiments/runs/<campaign_id>
	@$(UV) run python -m sl_eval.runner merge $(CAMPAIGN)
manifest-check: ## NFR-06 manifest completeness (counts only): make manifest-check CAMPAIGN=experiments/runs/<campaign_id>
	@$(UV) run python -m sl_eval.runner check $(CAMPAIGN)
analyze: ## Stats + figures (KG-19): make analyze CAMPAIGN=<dir> [OUT=analysis] [DESIGN=f] [R_FIT=f] [B=10000] [RESULTS=<eval campaign dir>]
	@test -n "$(CAMPAIGN)" || { echo "usage: make analyze CAMPAIGN=<dir> [OUT=analysis] [DESIGN=f] [R_FIT=f] [B=10000] [RESULTS=<eval campaign dir>]"; exit 2; }
	$(UV) run python -m sl_eval.stats analyze --campaign "$(CAMPAIGN)" --out "$(or $(OUT),analysis)" \
		$(if $(DESIGN),--design "$(DESIGN)") $(if $(R_FIT),--r-fit "$(R_FIT)") $(if $(B),--b $(B)) \
		$(if $(RESULTS),--results-dir "$(RESULTS)")
analyze-glmer: ## Registered H1 fit in the pinned R container: make analyze-glmer CELLS=<h1_cells.csv> OUT=<fit.json>
	@test -n "$(CELLS)" -a -n "$(OUT)" || { echo "usage: make analyze-glmer CELLS=<h1_cells.csv> OUT=<fit.json>"; exit 2; }
	docker build -q --platform linux/amd64 -t sl-kg19-glmer:dev infra/analysis/r-glmer >/dev/null
	docker run --rm --platform linux/amd64 -v "$(abspath $(dir $(CELLS)))":/in -v "$(abspath $(dir $(OUT)))":/out \
		sl-kg19-glmer:dev /in/$(notdir $(CELLS)) /out/$(notdir $(OUT))
	$(UV) run python -m sl_eval.stats bind-fit --cells "$(CELLS)" --fit "$(OUT)"
replay: ## Replay (KG-20): make replay MODE=action RUN=<unit dir> CONTROLS=off|monitor|full [DET=1] [STACK=http|fake] | make replay MODE=live CFG=<paired yaml> [STACK=...]
	@case "$(MODE)" in \
	  action) test -n "$(RUN)" -a -n "$(CONTROLS)" || { echo "usage: make replay MODE=action RUN=<unit dir> CONTROLS=off|monitor|full [DET=1]"; exit 2; }; \
	    $(STACK_ENV) $(UV) run python -m sl_eval.replay action --unit "$(RUN)" --controls $(CONTROLS) --stack $(or $(STACK),http) $(if $(filter 1,$(DET)),--determinism) ;; \
	  live) test -n "$(CFG)" || { echo "usage: make replay MODE=live CFG=<paired campaign yaml>"; exit 2; }; \
	    $(STACK_ENV) $(UV) run python -m sl_eval.replay live "$(CFG)" --stack $(or $(STACK),http) ;; \
	  *) echo "usage: make replay MODE=action|live ..."; exit 2 ;; \
	esac
prereg-freeze: ## Freeze the prereg (KG-16; Kunal, own terminal): make prereg-freeze DATE=YYYY-MM-DD [AMENDMENT=AMENDMENT-N] | DRY_RUN=1
	$(UV) run python -m sl_eval.prereg freeze $(if $(filter 1,$(DRY_RUN)),--dry-run,--date "$(DATE)") $(if $(AMENDMENT),--amendment "$(AMENDMENT)")
prereg-verify: ## Working tree vs the latest frozen prereg (F6): exit 1 on any drift
	@$(UV) run python -m sl_eval.prereg verify
verify-chain: ## Verify receipts: make verify-chain FILE=<receipts.json|jsonl> [KEYS=<public_keys.json> [CHECKPOINTS=<file> [RUN_ID=<uuid>] [ANCHOR_DIR=<dir>]]] [DECISIONS=<decisions.jsonl>] [CHAIN_ONLY=1]
	@test -n "$(FILE)" || { echo "usage: make verify-chain FILE=<receipts.json|jsonl> [KEYS=..] [CHECKPOINTS=..] [RUN_ID=..] [ANCHOR_DIR=..] [DECISIONS=..] [CHAIN_ONLY=1]"; exit 2; }
	$(UV) run sl-verify $(if $(filter 1,$(CHAIN_ONLY)),--chain-only) $(if $(KEYS),--keys "$(KEYS)") $(if $(CHECKPOINTS),--checkpoints "$(CHECKPOINTS)") $(if $(RUN_ID),--run-id "$(RUN_ID)") $(if $(ANCHOR_DIR),--anchor-dir "$(ANCHOR_DIR)") $(if $(DECISIONS),--decisions "$(DECISIONS)") "$(FILE)"
test-audit: ## Audit-chain verifier tests (KG-12)
	@$(UV) run pytest packages/audit-verifier/tests

# ---- skills gate (run install in YOUR terminal: plugins execute with your privileges) -----
skills-install: ## Install + verify your Claude plugins/skills: make skills-install [CARD=OM-06] [BIN=1]
	@$(PY) scripts/skills.py install $(CARD) $(if $(BIN),--with-binaries)
skills-check: ## Verify the skills gate: make skills-check [CARD=OM-06]
	@$(PY) scripts/skills.py check $(CARD)
skills-list: ## What you need and why
	@$(PY) scripts/skills.py list
skills-update: ## Re-pin vendored skills to upstream HEAD (commit the lock in a PR)
	@$(PY) scripts/skills.py install --update
skills-lint: ## Manifest + board skill references (CI)
	@$(PY) scripts/skills.py lint

# ---- Explorer HPC (your SSH session — Claude never handles credentials) ----------------
hpc-check: ## Explorer reachable without prompts
	@bash scripts/hpc.sh check
hpc-up: ## Submit infra/hpc/vllm.sbatch
	@bash scripts/hpc.sh up
hpc-status: ## Job state
	@bash scripts/hpc.sh status
hpc-tunnel: ## localhost:8001 -> compute node:8000
	@bash scripts/hpc.sh tunnel
hpc-health: ## GET /v1/models through the tunnel
	@bash scripts/hpc.sh health
hpc-logs: ## Tail the job log: make hpc-logs TAIL=100
	@bash scripts/hpc.sh logs
hpc-down: ## Cancel the job + close the tunnel
	@bash scripts/hpc.sh down
