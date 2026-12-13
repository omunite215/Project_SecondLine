# Evaluation (`packages/evaluation`) — PRIVILEGED

The evaluation package is where outcomes are scored and experiments are run. It contains:

- the **independent grader**, which compares a run's final ledger state and its action/decision/receipt logs with the hidden Truth (ADR-006),
- the **experiment runner** (campaigns, shards, manifests),
- **statistics** for the preregistered hypotheses H1–H3,
- **replay** (ADR-007),
- the **eval API** that the console reads.

It is the last step of the pipeline (agent proposes → gateway authorizes → ledger commits → grader scores) and is privileged, because it reads Truth.

**Owner:** Kunal. Om reviews the grader and owns the eval API contract. Python 3.12 · pandas/pyarrow · scipy/statsmodels · FastAPI.

## Status

| area | status |
|---|---|
| Grader (KG-06), scripted golden drivers (oracle / shortcut / retry / sloppy) | built, SCRIPTED |
| Runner (KG-15): campaigns, units, resume, `--shard i/n` | built |
| Stats (KG-19): cluster bootstrap, H1 GLMM, H2 paired, H3 pass^k, Holm | built; H1 is PROVISIONAL without the registered R fit (`make analyze-glmer`); `simulate` writes SIMULATED fixtures only |
| Replay (KG-20): action replay + paired live; `mode` required, modes never compared | built |
| Eval API (KG-21, `openapi/eval.yaml`) + deterministic export | built; replay creation without an injected engine answers 503 (PLANNED) |
| Prereg freeze (KG-16) | built; the real freeze is human-only |

No experiment finding is claimed here. Only a preregistered REAL LLM RUN campaign counts as a result.

## Layout (`src/sl_eval/`)

| path | what it does |
|---|---|
| `grader/` | Truth + ns export + logs → labels; agent narrative is never evidence; `ORACLE_MISMATCH` reported, never auto-fixed |
| `scripted/` | golden drivers |
| `runner/` | campaigns, units, manifests, shards, merge |
| `replay/` | action replay (re-keyed proposals, verified reset) + paired live |
| `stats/` | analysis; a second `make analyze` is byte-identical |
| `api/` | FastAPI eval API, results store, export builder (refuses truth keys, canaries, held-out campaigns) |
| `prereg/`, `pilot/` | preregistration freeze and pilot helpers |

## Run and test

```bash
make test-eval                                      # grader / runner / stats tests
make campaign CFG=<yaml> SHARD=1/2                  # a campaign shard (eval/blind: operator only)
make campaign-merge CAMPAIGN=experiments/runs/<id>
make manifest-check CAMPAIGN=experiments/runs/<id>
make analyze CAMPAIGN=<dir>                         # every number and figure, regenerated
make replay MODE=action RUN=<unit dir> CONTROLS=off
SL_EVAL_OPERATOR_TOKEN=… uv run uvicorn --factory sl_eval.api.app:from_env --port 8090
```

The eval API requires a bearer `SL_EVAL_OPERATOR_TOKEN` of 32 characters or more, or it won't start. It reads its results store at `experiments/results/<campaign_id>/` (written by campaigns; not in the repo yet), and every file there is schema-checked.

## Key interfaces

- Reads `packages/contracts/scenario/truth.schema.json` (`x-privileged`), `scenario/ns_export.schema.json`, `receipts/`, `runs/decision_log_entry.schema.json`.
- Implements `packages/contracts/openapi/eval.yaml` with shapes in `packages/contracts/eval/`.
- **Experiment integrity:** eval/blind campaigns stay sealed (409) until ANALYZED. Agent sessions are refused for eval/blind runs, analysis and the real prereg freeze. H1–H3 change only by recorded amendment.
- **Truth isolation:** Truth stays inside this package. Exports refuse truth keys in any spelling and `SLCANARY-` markers.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md) · rules: `.claude/rules/experiment-integrity.md`
- ADR-006 (independent grader) and ADR-007 (replay modes) are adopted in spec §25: [decision register](../../docs/adr/README.md)
- Spec §13 §14 (hypotheses, design), §12 (replay): `docs/spec/INDEX.md`
