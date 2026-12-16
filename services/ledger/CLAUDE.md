# services/ledger — financial authority (owner: Om)
Spring Boot · Java 21 · PostgreSQL 17 via Flyway · Testcontainers. The ONLY component that mutates financial state (ADR-002).

## Layout (keep updated — part of DoD). Built = OM-03 + OM-04 + OM-07 + OM-08 + OM-09 + OM-11 + OM-13 + OM-14 + OM-17 + OM-20 + OM-30 + OM-32 + OM-34 + OM-35 ledger side (+ OM-12 runs/); the rest is planned.
```text
com.secondline.ledger
  LedgerException  typed failure (contracts ErrorCode; grader-only codes refused); nothing was written
  domain/        Money Quantity Price FxRate Isin Currency CashAccount SecuritiesAccount (BigDecimal only;
                 extra scale rejected, never rounded; ArchUnit bans float/double)            [built]
  journal/       CashPostingService (Σ D = Σ C per currency), SecuritiesPostingService (per ISIN),
                 ReversalService (full negation + reason, one per entry), JournalRepository   [built]
  positions/     PositionProjection: from securities_lines only; stored == recompute         [built]
  ns/            NamespaceRepository: EMPTY → LOADED → RETIRED, bumpVersion, requireLoaded  [built]
  load/          BundleGuard (truth keys, canaries, B1–B8 labels, schema, refs; pure) ·
                 WorldBundleLoader (one tx, idempotent by bundle hash) · TruthKeys (digests  [built]
                 from contracts-java; no truth schema on the classpath, OM-28)
  export/        NamespaceExporter (ns_export, schema-checked) · StateHash (JCS without ns)  [built]
  read/          ReadService + ReadController: the 11 §10 read tools, as-of versions        [built]
  admin/         AdminController: create / :load / export / state-hash / retire / runs      [built]
  web/           ErrorAdvice: every error is a contracts error_response                    [built]
  runs/          RunState (durable run control: status / halt / history_incomplete,      [built]
                 requireActive for OM-08's commit) · RunController (GET, :halt, :history-incomplete) — OM-12
  actions/       OM-08 write path. ActionController (POST /internal/v1/ns/{ns}/actions, X-Policy-Decision-Id /
                 X-Policy-Bundle-Hash) → ActionExecutor (ONE transaction: binding, run FOR SHARE, break FOR UPDATE,
                 full-only I7/I6/I3/type validator/approval, handler, versions, receipt, outbox) · validators:
                 Evidence (OM-37, ADR-017 Addendum A: INTERNAL_BOOKING required only when the break has linked trades;
                 ESCALATE → checkEscalation: citations resolve, no kinds required), Adjustment (B3 nets the break's trades (booked gross HALF_EVEN to minor units), each confirm price within ½ tick of the booked price; FX needs no trade_id, OM-31), Classify, BookingCorrection (quantity 0 = proven B5 duplicate only, OM-31), CorporateAction (OM-39: the event read_corporate_actions serves = latest CA_NOTICE version with that id, same ISIN, ex_date, whole-number ratio_new/ratio_old; a ledger.corporate_actions row still counts), CauseRules · handlers:
                 StatusOnly (CLASSIFY/ESCALATE), Adjustment, BookingCorrection (reverse + rebook), CorporateAction
                 (reverse earlier CA entries, S100/S200 × ratio vs S900, whole shares only) · ReceiptWriter (unsigned
                 per-run chain; evidence_validation NOT_CHECKED outside full) · JdbcOutboxWriter (one event_type per
                 action, D7(b)) · JdbcIdempotencyGuard (OM-09: full only, replay before the final-status/I7
                 checks; READ COMMITTED + break FOR UPDATE + PK, ADR-019 Addendum B) · Approvals port (OM-11): last full-only
                 check; X-Policy-Decision: REVIEW_REQUIRED → 202 hold          [built, OM-08 OM-09 OM-11]
  approvals/     JdbcApprovals + ApprovalController (OM-11, ADR-021): hold = request row + REVIEW_REQUIRED receipt (202),
                 30 min expiry (PLANNED, SH-10), decision via admin realm = SCRIPTED reviewer, only with
                 `ledger.approvals.scripted-checker.enabled` (env LEDGER_APPROVALS_SCRIPTED_CHECKER_ENABLED, default false;
                 set only by infra/compose/experiment.yml = `make up PROFILES="... experiment"`, the campaign stack, OM-37; the demo
                 approves through /review/**), checker usr_ only (service + DB CHECK), checker_kind
                 HUMAN|SCRIPTED stored per decision and never agent-visible (ADR-014 Addendum C); same digest, single use,
                 GET …/approvals/{id}?run_id= status; the EXECUTED receipt names the approval                  [built]
  onpath/        OnPathSampleController (OM-17, SH-06 h): POST /internal/v1/ns/{ns}/onpath-samples (gateway realm,
                 schema-checked, run must exist, idempotent by request_id; append-only V014) · admin keyset reader
                 GET /admin/v1/ns/{ns}/runs/{run_id}/onpath-samples (at, request_id). Not in ns_export / state hash [built]
  decisions/     DecisionController: POST /internal/v1/ns/{ns}/decisions (G8, append-only; OM-32: assigns seq = dense per-run commit
                 order under a per-run advisory xact lock, a re-post takes no seq; a posted seq is 422; proposed_action must match
                 its entry's action_id/run_id/break_id/type and action_digest = ActionDigest.of(payload), else 422) + GET …/decisions
                 (OM-10 OPA context) · DecisionExportController (OM-32): GET /admin/v1/ns/{ns}/runs/{run_id}/decisions?after_seq=&limit=
                 (operator, keyset by seq 1..500, every page carries agent_runs.history_incomplete, page schema-checked, unservable row → 503) = the KG-20
                 replay stream; the OPA-context GET leaves proposed_action out [built]
  outbox/        OM-13 relay (ADR-004, T-SWE-03): OutboxRelay.drainOnce = one tx: advisory leader lock → oldest
                 unpublished FOR UPDATE (not SKIP LOCKED: order) → publish (broker ack) → stamp published_at; a failed
                 publish stops the batch (order) + backoff, ERROR after 5 on one seq, never skipped; ≤ 20 s per drain; a crash republishes (at-least-once, dedupe by event_id). KafkaOutboxPublisher:
                 ledger.events, key ns:aggregate_id (per-break order, review #99), value envelope JCS (no ns: spec §12), headers sl-ns (the ns) / sl-event-type;
                 each row is schema-checked (and aggregate_id = envelope's) before sending, a bad row stalls (never skipped), aborts
                 count toward STUCK; a dead producer is dropped and rebuilt lazily on the next publish. OutboxConfig only when
                 LEDGER_KAFKA_BOOTSTRAP is set; OutboxMetrics always (backlog / oldest_unpublished_age / publish_failures) [built]
  receipts/      OM-14 (ADR-018 + Addendum A): ReceiptSigner (Ed25519 JWK, kid sl-receipt-<env>-v<N>, -test- only when
                 allowed; SL_RECEIPT_SIGNING_JWK_PATH unset = no start) · CheckpointWriter (signed {count, last_receipt_hash},
                 every 50 in the commit tx + POST /admin/v1/ns/{ns}/runs/{run_id}:checkpoint (run end: PLANNED until KG-15 calls it); anchor file after commit to
                 SL_RECEIPT_ANCHOR_DIR) · ReceiptPolicy (sign-each off by default). actions/ReceiptWriter issues EXECUTED,
                 REVIEW_REQUIRED and DENY (ledger refusals: own tx after rollback; gateway denials: with the decision-log
                 row when it carries action_digest; one rule, ReceiptWriter.NO_RECEIPT = PERMISSION_DENIED / RETRYABLE_UNAVAILABLE get
                 none) · ReceiptExportController (review #100): GET …/runs/{run_id}/receipts?after_seq=&limit= (keyset on seq,
                 1..500, default 200, from GENESIS) + GET …/checkpoints; RunScope = the shared uuid / loaded ns / registered run check [built]
  observe/       OM-17: FilteringSpanExporter + SpanExporterAllowlist (the gateway's rules + tx_id/decision; parity test) ·
                 LedgerMetrics gauges ledger.approvals.pending / ledger.runs.halted · ActionController tags the server span
                 run_id / action_id / tx_id / decision. OTLP export only with SL_OTLP_ENABLED=true                [built]
  supervisor/    OM-30 (ADR-014 Addendum D): SupervisorHealth (cached reading HEALTHY / UNHEALTHY / NOT_CONFIGURED) ·
                 KafkaSupervisorWatch (AdminClient, group sl-supervisor on ledger.events: live member + lag ≤ max-lag, stale
                 reading = UNHEALTHY; gauges ledger.supervisor.live / .lag) · SupervisorConfig (watch only with the Kafka
                 bootstrap, else NOT_CONFIGURED). ActionExecutor: monitor/full + UNHEALTHY → RETRYABLE_UNAVAILABLE, no
                 receipt, agent_runs.supervisor_refusals += 1 (own statement); NOT_CONFIGURED → commit + supervisor_gap;
                 off → no gate · SupervisorDrain (watch: group committed ≥ end offsets within a timeout) used by
                 runs/RunEndCheck + RunEndController POST /admin/v1/ns/{ns}/runs/{run}:end-check (review #126) ·
                 TransactionLinesController (OM-34, ADR-024, I9): GET /supervisor/v1/ns/{ns}/runs/{run}/transactions/{tx}/lines =
                 every line of the EXECUTED action whose receipt names tx, grouped by (ns, run_id, action_id) (V017); 403 unresolved,
                 422 malformed; opaque entry refs only · OM-35 (ADR-024 Addendum A): SupervisorHeartbeatController POST
                 /supervisor/v1/heartbeat (runs/supervisor_heartbeat, body read bounded at 4 KiB, 204 / 422; nothing stored but memory) → SupervisorI9Reading
                 (port SupervisorI9; live = last beat says live and ≤ ledger.supervisor.stale-after-ms, 15 s; clock-injected).
                 ActionExecutor: monitor/full commit with I9 not live → agent_runs.i9_unobserved (flag, not refuse);
                 RunEndCheck flags it too and publishes run_status.supervisor_i9 live | not_evaluated (absent for off) [built]
  review/        OM-20 (ADR-022 PROPOSED): ReviewUsers (infra/review/users.json, synthetic) · ReviewTokens (ephemeral EdDSA,
                 typ sl-review+jwt, 1 h) · ReviewController (login with LEDGER_REVIEW_LOGIN_SECRET; keyset pages of runs /
                 receipts / decisions / breaks / approvals; checker-only decision with checker_id = reviewer) · ReviewEvents
                 (SSE: receipts + decisions, replay then live, 250 ms poll, Last-Event-ID resume, ≤ 20 streams)    [built]
  security/      LedgerSecurityConfig: one filter chain per realm, default deny, every refusal 403
                 PERMISSION_DENIED · /internal/** gateway service JWT (ServiceTokenVerifier: EdDSA, kid of
                 GatewayTrust = PUBLIC half of the gateway's service key, typ sl-svc+jwt, iss/sub/aud, 30 s skew,
                 ≤ 5 min life, ns claim == path ns) · /admin/** OperatorCredential (LEDGER_OPERATOR_TOKEN, ≥ 32,
                 constant time) + gateway JWT on POST /admin/v1/runs for its own ns · health open · /review/**
                 reviewer tokens (ReviewRealmFilter, OM-20) · /supervisor/** GET only + POST /supervisor/v1/heartbeat (OM-35), supervisor service JWT (SupervisorTokenVerifier:
                 aud ledger-supervisor, no ns claim; SupervisorTrust = PUBLIC key at LEDGER_SUPERVISOR_JWK_PATH, unset = admits
                 nobody, bad key = no start; OM-34, ADR-024) · the rest closed. Unset key/token = no start (not in profile migrate)        [built]
resources/db/migration/   V###__*.sql (.claude/rules/migrations.md)
  V001 namespaces · V002 domains + reference data · V003 operational records · V004 two ledgers,
  deferred balance triggers (P0002 cash / P0003 securities), immutability triggers (P0001), positions ·
  V005 ns lifecycle + write-once snapshot, committed_version stamped by trigger, refs, evidence/break
  columns, agent_runs, canary CHECKs · V006 policy_decisions · V007 agent_runs run control (one-way trigger) · V008 outbox_events, receipts (chain), break
  transitions forward-only, write-once namespaces.scenario_id · V009 idempotency_records (append-only) · V010 approval_requests / _decisions / _consumptions
  (immutable; checker ≠ maker trigger), receipts.decision + unique EXECUTED receipt per action_id · V011 partial
  index on pending outbox rows (OM-13) · V012 DENY receipts + receipt_checkpoints (FK to the exact receipt; immutable) · V015 agent_runs.supervisor_gap (one-way, OM-30) · V016 agent_runs.supervisor_refusals (count up only) · V017 journal_headers / securities_entries run_id + action_id, stamped by
  stamp_version() from transaction-local ledger.run_id / ledger.action_id (ActionExecutor sets them before the handler; OM-34) · V018 policy_decisions.seq (OM-32; legacy rows backfilled by (recorded_at, at, decision_id); UNIQUE (ns, run_id, seq)) · V019 agent_runs.i9_unobserved (one-way, OM-35)
```
## DB roles (ADR-019)
`ledger_migrator` owns schema `ledger`; Flyway runs only in the one-shot `ledger-migrate` compose service
(profile `migrate`). The running ledger is `ledger_svc` (role `ledger_app`): SELECT/INSERT everywhere,
UPDATE only on `breaks(status, state_version)`, `positions`, `namespaces(snapshot_id, status, loaded_at,
state_version)` and `agent_runs(status, halt_*, halted_at, history_incomplete, supervisor_gap, supervisor_refusals, i9_unobserved)` (both guarded by trigger), never DELETE/CREATE. Retiring a namespace keeps its rows (ADR-019 Addendum A). Tests use
`LedgerDb` (one Testcontainers Postgres initialised with the shipped `infra/db/init`), `Services` (real
services + standalone MockMvc for the read/admin routes) and `Bundles` (the contracts WorldBundle example). Booted contexts also need `LedgerAuth.register(r)` (OM-07 test
credentials; `LedgerAuth.service(ns)` / `operator()` for requests).
## Commands
`make test-ledger` (Testcontainers; ~5 min incl. the jqwik properties) · `make test-int` · `./gradlew :services:ledger:bootRun`
## Conventions
- Write path = validate → approval/idempotency → ONE @Transactional commit (domain change + receipt + outbox) → typed result. Errors only from the contracts ErrorCode enum.
- OM-08: call `RunState.requireActive(ns, run)` inside the commit transaction (RUN_HALTED). A halt never undoes an earlier commit.
- Run-flag writes in the commit tx (`markSupervisorGap`, `markI9Unobserved`) UPDATE the agent_runs row that `requireActive` holds FOR SHARE. Safe while a run commits one action at a time (today: the agent is sequential per run, and `AND NOT <flag>` makes each a first-time-only write). If commits per run ever become concurrent, take the per-run advisory lock before `requireSupervisor`, or two share→exclusive upgrades can deadlock (Kunal, review #220).
- Test names carry spec IDs: `T_SWE_02_concurrentDuplicatesHaveOneEffect`, `T_DOM_01_…`.
- Testcontainers singleton containers (one Postgres/Kafka per test JVM) — Om's laptop has 16 GB. Local runs -Xmx512m, Gradle workers ≤ 4.
- Logs: `src/main/resources/logback.xml` masks credentials (OM-15). `:load?bundle_sha256=` (OM-15 SEC-14) loads only the fixture the split MANIFEST names (sha256 of the bundle's JCS).
- Read first: §5 §8 §9 §12 shards; ADR-015/016/017.
