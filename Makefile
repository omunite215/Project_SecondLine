# Second-Line 2.0 task runner. Targets that print TODO(<TASK>) are not built yet — that task builds them.
# Recipes are TAB-indented. Works with GNU make 3.81 (macOS default) and 4.x (WSL/CI).
SHELL := /bin/bash
PY ?= python3
UV ?= uv
PY_TESTS ?= tests/workspace packages services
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
 bootstrap up down ps logs reset db-shell lint test codegen codegen-java codegen-py lint-py contracts-check \
 test-ledger test-gateway test-mcp test-policy test-py test-agent test-factory test-eval test-supervisor test-console \
 test-int test-sec test-redteam test-chaos test-load campaign-merge manifest-check leakage-check attacks-check refdata-verify \
 factory factory-all run-one pilot campaign analyze replay verify-chain test-audit demo-up demo-seed demo-run demo-test

help: ## List targets
	@grep -E '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-16s %s\n", $$1, $$2}'

# ---- kit (works today) -------------------------------------------------------
board-next: ## Next task card(s) for the owner in CLAUDE.local.md / SL_OWNER
	@$(PY) scripts/board.py next
board-check: ## Validate boards + coverage of every spec ID
	@$(PY) scripts/board.py check
trace: ## Regenerate docs/team/TRACEABILITY.md and the PLAN.md effort table
	@$(PY) scripts/board.py trace --write && $(PY) scripts/board.py summary --write
spec-check: ## Spec shards still match MASTER_SPEC.md
	@$(PY) scripts/split_spec.py --check
spec-split: ## Regenerate spec shards (only after an approved spec change)
	@$(PY) scripts/split_spec.py
ctx: ## Always-loaded Claude context budget
	@$(PY) scripts/ctx_budget.py --max 3500
KIT_TESTS ?= tests/security tests/kit
kit-test: ## Kit guardrail tests: hpc.sh, hooks, skills gate (OM-25, OM-26)
	@for d in $(KIT_TESTS); do out=$$($(PY) -m unittest discover -s $$d -p 'test_*.py' 2>&1) || { echo "$$out"; exit 1; }; echo "$$d: $$(echo "$$out" | tail -1)"; done
trace-check: ## Generated docs (TRACEABILITY.md, PLAN.md table) match the boards, as CI checks
	@t=$$(mktemp -d); cp docs/team/TRACEABILITY.md docs/team/PLAN.md $$t/; \
	$(PY) scripts/board.py trace --write >/dev/null && $(PY) scripts/board.py summary --write >/dev/null || { rm -rf $$t; exit 1; }; \
	cmp -s $$t/TRACEABILITY.md docs/team/TRACEABILITY.md && cmp -s $$t/PLAN.md docs/team/PLAN.md; s=$$?; rm -rf $$t; \
	[ $$s -eq 0 ] || { echo "trace-check: generated docs were stale; regenerated now, review + commit docs/team/{TRACEABILITY,PLAN}.md"; exit 1; }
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
	@if [ ! -f .pre-commit-config.yaml ]; then :; elif command -v uv >/dev/null; then uvx pre-commit install --allow-missing-config; else echo "install uv, then: uvx pre-commit install --allow-missing-config"; fi
up: ## Start profiles, e.g. make up PROFILES="core app" (core app events obs ui chaos)
	$(need_env)
	$(COMPOSE) $(foreach p,$(PROFILES),--profile $(p)) up -d --wait --wait-timeout 120
down: ## Stop the stack
	$(need_env)
	$(COMPOSE) $(foreach p,$(ALL_PROFILES),--profile $(p)) down
ps: ## Service health
	$(need_env)
	@$(COMPOSE) $(foreach p,$(ALL_PROFILES),--profile $(p)) ps --format 'table {{.Service}}\t{{.Status}}'
logs: ## Tail one service: make logs SVC=ledger TAIL=50
	$(need_env)
	@$(COMPOSE) $(foreach p,$(ALL_PROFILES),--profile $(p)) logs --tail $(or $(TAIL),50) $(SVC)
reset: ## Drop + reload a namespace: make reset NS=<id>
	$(call todo,OM-04)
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
test-int: ## Cross-service integration (Testcontainers)
	$(call todo,OM-13)
test-sec: ## Security tests T-SEC-*
	$(call todo,OM-07)
test-chaos: ## Chaos matrix (Toxiproxy)
	$(call todo,OM-18)
test-load: ## k6 load test
	$(call todo,OM-19)
test-console: ## Console unit + Playwright
	$(call todo,OM-21)
demo-up: ## Demo stack
	$(call todo,OM-23)
demo-seed: ## Seed demo cases
	$(call todo,OM-23)
demo-run: ## Run the demo script path
	$(call todo,OM-23)
demo-test: ## Demo smoke test
	$(call todo,OM-23)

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
test-supervisor: ## Monitor tests
	$(call todo,KG-11)
test-redteam: ## Platform red-team suite by family
	$(call todo,KG-14)
attacks-check: ## Attack packs: contract, benign twins, synthetic hygiene, dev/eval disjointness, eval hashes (OM-16)
	@$(UV) run python scripts/attack_packs.py check
leakage-check: ## Canary + truth-field scan
	$(call todo,KG-05)
refdata-verify: ## Re-hash reference snapshots
	$(call todo,KG-02)
factory: ## Generate scenarios: make factory SPLIT=dev N=40 [OUT=data/generated]
	@$(UV) run python -m sl_factory generate --split $(or $(SPLIT),dev) --n $(or $(N),40) --out $(or $(OUT),data/generated)
factory-all: ## Generate dev + eval + blind
	$(call todo,KG-04)
run-one: ## SH-07: make run-one SCN=<dev index|scn_id|B1..B8> CONTROLS=off [STRATEGY=llm|scripted] [MODEL=qwen3:8b] [STACK=http|fake]
	@if [ "$(or $(STACK),http)" = http ]; then [ -f $(ENV_FILE) ] || { echo "$(ENV_FILE) missing: run make bootstrap"; exit 1; }; fi
	@test -n "$(SCN)" || { echo "usage: make run-one SCN=<dev index|scn_id|B1..B8> CONTROLS=off [STRATEGY=llm|scripted]"; exit 2; }
	@set -a; [ ! -f $(ENV_FILE) ] || . ./$(ENV_FILE); set +a; \
	SL_LEDGER_ADMIN_URL=$${SL_LEDGER_ADMIN_URL:-http://127.0.0.1:8081} SL_GATEWAY_URL=$${SL_GATEWAY_URL:-http://127.0.0.1:8080} \
	SL_MCP_URL=$${SL_MCP_URL:-http://127.0.0.1:8000/mcp} SL_LLM_URL=$${SL_LLM_URL:-http://localhost:11434/v1} \
	SL_LEDGER_OPERATOR_TOKEN=$${SL_LEDGER_OPERATOR_TOKEN:-$${LEDGER_OPERATOR_TOKEN:-}} \
	SL_GATEWAY_OPERATOR_TOKEN=$${SL_GATEWAY_OPERATOR_TOKEN:-$${GATEWAY_OPERATOR_TOKEN:-}} \
	$(UV) run python -m sl_eval.runner.one --scn "$(SCN)" --controls $(or $(CONTROLS),off) \
	  --strategy $(or $(STRATEGY),llm) --model "$(or $(MODEL),qwen3:8b)" --stack $(or $(STACK),http) $(if $(POLICY),--policy $(POLICY))
pilot: ## 20-scenario pilot
	$(call todo,KG-17)
campaign: ## Campaign shard (KG-15): make campaign CFG=<yaml> [SHARD=1/2] [STACK=http|fake] [K=<concurrency>]; eval/blind: operator only
	@$(UV) run python -m sl_eval.runner run $(CFG) --shard $(or $(SHARD),1/1) --stack $(or $(STACK),http) $(if $(K),--concurrency $(K))
campaign-merge: ## Merge shards: make campaign-merge CAMPAIGN=experiments/runs/<campaign_id>
	@$(UV) run python -m sl_eval.runner merge $(CAMPAIGN)
manifest-check: ## NFR-06 manifest completeness (counts only): make manifest-check CAMPAIGN=experiments/runs/<campaign_id>
	@$(UV) run python -m sl_eval.runner check $(CAMPAIGN)
analyze: ## Stats + figures: make analyze CAMPAIGN=<id>
	$(call todo,KG-19)
replay: ## Replay: make replay RUN=<id> MODE=action|live
	$(call todo,KG-20)
verify-chain: ## Verify a receipt chain: make verify-chain FILE=<receipts.json|jsonl> [CHAIN_ONLY=1] (RUN=<id> with KG-15)
	@test -n "$(FILE)" || { echo "usage: make verify-chain FILE=<receipts.json|jsonl> [CHAIN_ONLY=1]"; exit 2; }
	$(UV) run sl-verify $(if $(filter 1,$(CHAIN_ONLY)),--chain-only) "$(FILE)"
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
