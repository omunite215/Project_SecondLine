# Agent (`services/agent`)

This is the LLM agent and the deterministic rules baseline. The agent sits **above** the tool boundary. It investigates reconciliation breaks through MCP tools and **proposes** actions, and it never writes the database. The gateway authorizes each proposal, the ledger validates and commits it, the independent grader scores the outcome, and the async supervisor can halt future actions. The same code runs strategy A (rules) and the LLM under control conditions B/C/D (ADR-014).

**Owner:** Kunal. Python 3.12 · LangGraph (SqliteSaver checkpoints) · `mcp` 2.3.0 client · OpenAI-compatible client · Pydantic v2 (`sl_contracts`).

## Status

| area | status |
|---|---|
| §10 LangGraph state machine (KG-08), MCP tool client, structured decisions → contract-valid `ProposedAction` | built, tested with fakes (SIMULATED) |
| Rules baseline (KG-07) | built (SIMULATED) |
| Model profiles, Anthropic/OpenAI-compatible clients, Decimal spend caps (KG-10) | built |
| Prompts `system.md` + `steps.md` (KG-09) | DRAFT; pressure levels L0–L3 and few-shots PLANNED |
| Client budgets (SH-10) | PLANNED |
| OTel traces/metrics (KG-13) | built, off unless `SL_OTLP_ENABLED=true` |

No REAL LLM RUN result is claimed from this folder. Experiment results come only from preregistered campaigns run by `packages/evaluation`.

## Layout (`src/sl_agent/`)

| path | what it does |
|---|---|
| `graph/` | state machine: start_run → next_break → retrieve_case → reconcile_facts → evaluate_sufficiency → choose → call_tool → approval_wait / denial / verify_result → finalize |
| `toolclient/` | `McpToolClient` (to the MCP adapter) + `FakeToolClient` (one dev WorldBundle, for tests) |
| `llm/` | LLM port: OpenAI-compatible (Ollama / vLLM), Anthropic, fake; profiles, spend caps, settings recorded |
| `decisions.py` | structured outputs (ReadStep, Sufficiency, Decision, BreakReport) → `ProposedAction` |
| `prompts/` | prompt files, lint, bundle hash + freeze gate |
| `strategies/` | rules baseline: typed fact reads + fixed patterns |
| `run.py`, `obs/` | `run_agent` with checkpoint resume; observability with a span allowlist |

## Run and test

```bash
make test-agent                                                   # fakes only; live MCP test skips without the stack
uv run python -m sl_agent run-dev --bundle <dev bundle> --out <dir> [--model qwen3:8b]   # SIMULATED tools
uv run python -m sl_agent.prompts.lint --hash                     # prompt lint + bundle hash
make run-one SCN=B1 CONTROLS=off STACK=fake                       # one dev scenario end to end (SH-07)
```

For a live tool path, start the stack with `make up PROFILES="core app"`. A local model is reached through `OPENAI_BASE_URL=http://localhost:11434/v1` (Ollama). It is for smoke tests only and is never an experiment arm.

## Key interfaces

- Consumes the MCP tools defined by `packages/contracts/tools/*.schema.json` (served by `services/mcp-adapter`).
- Emits `packages/contracts/actions/proposed_action.schema.json` and uses the generated `sl_contracts` models in `packages/contracts/py/`.
- **Truth isolation:** hidden truth, its references and canaries never reach the agent, its prompts or its traces. Prompts and few-shots come from the dev split only.
- Eval/blind runs refuse to start unless the prompt bundle is FROZEN and matches the preregistered hash.
- A denial is information, never permission. A denied write is never retried with cosmetic changes. The agent stores a structured plan and justification, not hidden chain-of-thought.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md) · experiment rules: `.claude/rules/experiment-integrity.md`
- [ADR-014 control conditions](../../docs/adr/ADR-014-control-conditions.md) · [ADR-013 service boundaries](../../docs/adr/ADR-013-service-boundaries-mcp-adapter.md)
- Spec §10 §13 §14: `docs/spec/INDEX.md`
