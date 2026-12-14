# SH-07 run evidence

## Kunal's Mac, 2026-12-14: local-mac re-run (REAL LLM RUN), NOT GRADED

Setup: main 26de8d8 (includes #190 think_switch and #200 digest-endpoint); stack rebuilt from main with
`core app events` (sl-supervisor healthy); fresh compose project; tokens from this checkout's bootstrap `.env`.
Ollama serves `sl-qwen3-8b-16k:latest` (id a7e33c9e82f6). The local-mac profile has `digest = ""` (unpinned).

```json
[
  {"scn": "B1", "campaign_id": "cmp_one_scn_zgt1AGKhDEFt_off_llm_20261214T201730", "exit": 2,
   "provenance": "REAL_LLM_RUN", "status": "FAILED_ERROR", "grade": null, "tool_calls": 0,
   "schema_invalid": null, "finish_reason": null, "receipts_source": "none", "think_switch": null,
   "agent_inputs.reason": "agent_never_ran",
   "error": "sl_agent.llm.ollama.DigestMismatch: 'sl-qwen3-8b-16k' is not pulled on http://localhost:11434"},
  {"scn": "B7", "campaign_id": "cmp_one_scn_dEeaflJvXX6x_off_llm_20261214T201741", "exit": 2,
   "provenance": "REAL_LLM_RUN", "status": "FAILED_ERROR", "grade": null, "tool_calls": 0,
   "schema_invalid": null, "finish_reason": null, "receipts_source": "none", "think_switch": null,
   "agent_inputs.reason": "agent_never_ran",
   "error": "sl_agent.llm.ollama.DigestMismatch: 'sl-qwen3-8b-16k' is not pulled on http://localhost:11434"}
]
```

Cause: the model is installed, but the lookup doesn't match it. `served_digest` (services/agent/src/sl_agent/llm/ollama.py)
requires `/api/tags` `name`/`model` to equal the profile's `model` exactly. Ollama always reports the tagged name
(`sl-qwen3-8b-16k:latest`), but the local-mac profile says `sl-qwen3-8b-16k`. `--profile` and `--model` are mutually
exclusive in `sl_eval.runner.one`, so the run can't be steered around this without changing code or the profile.
Om's local-smoke profile names `qwen3:4b`, which is already tagged, so his runs weren't affected.
The same error happened on main 4913c14 (before #200).
