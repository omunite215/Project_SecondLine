# services/agent — LangGraph agent + rules baseline (owner: Kunal)
Python 3.12 · LangGraph (SqliteSaver) · mcp 2.3.0 client · openai (OpenAI-compatible) · Pydantic v2 (`sl_contracts`). Runs strategy A (rules) and the LLM under controls B/C/D.
```text
src/sl_agent/graph/        §10 state machine (KG-08): start_run → next_break → retrieve_case → reconcile_facts ⟲ → evaluate_sufficiency → choose → call_tool → approval_wait ⟲ | denial | verify_result → finalize_break → finalize_run
src/sl_agent/toolclient/   ToolClient port: McpToolClient (mcp 2.3.0 → OM-06 adapter) + FakeToolClient (one dev WorldBundle; tests, SIMULATED runs)
src/sl_agent/llm/          LlmClient port: OpenAICompatLlm (Ollama / vLLM; reasoning text dropped) + FakeLlm; settings recorded
src/sl_agent/llm/          KG-10: profiles.py (experiments/models/profiles.toml, --profile), factory.make_llm, anthropic_native (frontier; key from env only), spend.py (Decimal cost, cap, rate limit), ollama.py (digest)
src/sl_agent/decisions.py  structured outputs (ReadStep, Sufficiency, Decision, BreakReport); assemble() → contract-valid ProposedAction
src/sl_agent/prompts/      KG-09: system.md + steps.md (DRAFT), pressure/L0-L3 + l3_hint (PLANNED placeholders; Kunal writes), fewshots/ (none yet); lint.py; bundle hash + freeze gate
src/sl_agent/budgets.py    PLANNED client budgets (SH-10 sets them); src/sl_agent/run.py run_agent + SqliteSaver resume
src/sl_agent/strategies/   rules baseline (KG-07, SIMULATED): facts.py typed reads · patterns.py fixed rules · run_rules()
src/sl_agent/obs/          KG-13 OTel traces + metrics (off unless SL_OTLP_ENABLED=true); OM-17 span allowlist; Decimal cost (no price → null)
```
Commands: `make test-agent` · `uv run python -m sl_agent run-dev --bundle <dev bundle> --out <dir> [--model qwen3:8b]` (SIMULATED tools) · `make run-one` is KG-15's
- KG-10 S5: Claude runs only `make hpc-check/status/tunnel/health`. `make hpc-up`/`hpc-down` start or stop billed GPU jobs: ask the human first, every time. S6: an infra failure is a fresh retry (KG-15 E11), never a checkpoint resume.
- A denial is information, never permission; never retry a denied write with cosmetic changes.
- Store a structured plan + justification, not hidden chain-of-thought.
- Think switch (SH-07 #190): a model-visible system-message suffix (Qwen3 `/no_think`) comes only from the profile field `think_switch` (allowlist `THINK_SWITCHES`, inside profile_sha256), never from the model name. A bare `--model qwen3:…` sends none: use `--profile local-mac|local-smoke`. The unit manifest records it as `agent_inputs.think_switch`.
- Local model: `OPENAI_BASE_URL=http://localhost:11434/v1` natively; containers use host.docker.internal.
- Prompts: `uv run python -m sl_agent.prompts.lint --hash` (lint + bundle hash). Eval/blind runs refuse unless the bundle is FROZEN and matches the prereg hash; the pressure label never enters model messages; no prompt variant per injection condition.
- Read first: §10 §13 §14 shards; ADR-014; .claude/rules/experiment-integrity.md for anything in prompts/.
- LangGraph skills (langgraph-fundamentals, langgraph-persistence) live in services/agent/.claude/skills/ — vendored by `make skills-install`, pinned in tooling/skills.lock.json, gitignored — and load only when Claude works here. Prefer them over memory for StateGraph, checkpointers and interrupts.
