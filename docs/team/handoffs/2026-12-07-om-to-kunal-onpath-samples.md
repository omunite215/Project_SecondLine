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
- Gateway overhead = `onpath_ms − ledger_ms`. Under (c) as signed, this overhead **includes** `decision_log_ms` and the
  `policy_context` and `run_state` ledger calls (only read/postAction are in `ledger_ms`). Their times are on
  `gateway.ledger.call{kind}` if you want them apart.

**Completeness**: samples are written off the request thread, through a bounded queue (10k).
- A full queue → `gateway.onpath_sample_dropped`.
- A 5xx or unreachable ledger is retried with exponential backoff: 5 attempts, waits of 100/200/400/800 ms,
  `gateway.onpath_sample_retried`. This is safe because the write is idempotent by `request_id`. It matters because a
  failed write is likeliest when the ledger is slow, i.e. in the p99 tail (review #110).
- A schema failure or a 4xx is not retried. That, or a write still failing after the last attempt, →
  `gateway.onpath_sample_missed` plus an audit log line.
- None of these changes a response.

**Run inclusion rule (fail closed; proposed prereg wording for (h), for you to sign).** The counters are untagged and
only exported with the obs profile, so the rule doesn't rest on them:
> For each run, the analysis joins its on-path samples (ledger-admin `…/onpath-samples`) to its decision-log entries
> on `request_id`, counting only entries that carry a `request_id`. A run is complete iff the two `request_id` sets are
> equal. An incomplete run (a missing sample, or a sample without a decision entry) is flagged and excluded from the
> H2(3) pooled p99. The analysis output lists the excluded run_ids and reports their count and the number of
> missing samples next to H2(3). A non-zero count is never silently dropped.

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
