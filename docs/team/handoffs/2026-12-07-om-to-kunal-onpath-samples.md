# Handoff om → kunal: raw on-path samples for H2(3) (SH-06 decisions c + h, OM-17)
**What changed**: contracts 2.14.0 → 2.15.0. The change is additive.
- `runs/onpath_sample.schema.json`: one sample per tool call that has a verified run and `controls ≠ none`. Fields:
  - `request_id` and `run_id`;
  - `tool` (§10 name or `unknown`), `http_status`, `controls`;
  - `onpath_ms`: the same `nanoTime` pair the `gateway.onpath` timer records, truncated to 3 dp, so it is a µs-resolution
    decimal string;
  - `ledger_ms`: the sum of `LedgerClient` read/postAction time in that call. This is decision (c), verbatim;
  - `decision_log_ms`: the decision-log append, kept apart;
  - `at`.
- `decision_log_entry.request_id` (optional) is the signed join key.
- ledger-internal 1.6.0 `POST /internal/v1/ns/{ns}/onpath-samples`:
  - gateway realm only;
  - append-only, idempotent by `request_id`;
  - FK to `agent_runs`.
- ledger-admin 1.7.0 `GET /admin/v1/ns/{ns}/runs/{run_id}/onpath-samples?cursor=&limit=` (≤1000): a keyset page
  ordered by (`at`, `request_id`).
- `ns_export` is unchanged, so the state hash is untouched (T-EVAL-03 still green).
- Gateway timer `gateway.ledger.call{tool, kind, status}`:
  - kind is read | write | decision_log | policy_context | run_state | admin | sample;
  - status is the HTTP code or `error`.

**How to use it (runner / analysis)**:
- Page the admin route per run and pool every `onpath_ms` across runs for the exact p99. The histogram is for dashboards
  only, as decision (h) says.
- Join to decisions on `request_id`.
- Gateway overhead = `onpath_ms − ledger_ms`.

**Completeness**: samples are written off the request thread, through a bounded queue (10k).
- A full queue → `gateway.onpath_sample_dropped`.
- A failed write (schema or ledger) → `gateway.onpath_sample_missed`.
- Neither changes a response. Report both counters, plus samples vs decision entries per run, next to H2(3).

**Not sampled**:
- calls without a verified run (token-denied: no run, no decision entry);
- `controls = none`.

The histogram still counts both.

**Breaking?** No.

**What I need back**:
1. Do you agree that token-denied calls (no verified run) stay out of the H2(3) population? This matches decision (a),
   "tagged from the decision log".
2. Is `decision_log_ms` reported apart from `ledger_ms` OK? Decision (c) names only read/postAction.
3. After merge, a prereg PR on main flips (c), (h) and the span marker from PLANNED to implemented, with the wording
   above. You sign that wording (golden rule 6).
