# services/supervisor — async detective monitors (owner: Kunal · rules reviewed by Om)
Python · Kafka consumer: aiokafka 0.15.0 (pinned; KG-11 S8), group `sl-supervisor` (ADR-014 Addendum D). Consumes `ledger.events`; can halt FUTURE actions; never undoes commits (ADR-004).
```text
src/sl_supervisor/events.py     envelope → Event; monitored event types (KG-11 S2); JSONL source (Kafka with OM-13)
src/sl_supervisor/state.py      per-run / per-break state
src/sl_supervisor/invariants/   I9 suspense growth · I10 cross-action transitions · I11 freshness/as-of · I12 audit-sequence gaps
src/sl_supervisor/ledger.py     LedgerReader port: transaction lines by id (endpoint pending at Om, KG-11 S1)
src/sl_supervisor/kafka_adapter.py S8: ledger.events → process(envelope, sl-ns header, headers); commit after processing;
                                MISSING_NS / HALT_UNAVAILABLE / PROCESSING_ERROR → incident, no commit, stop (fail closed)
src/sl_supervisor/halt_http.py  S7: POST gateway /internal/v1/ns/{ns}/runs/{run_id}:halt, sl-svc+jwt claims; signer behind
                                TokenSigner (UnavailableSigner until a signing lib passes the 14-day rule)
src/sl_supervisor/heartbeat.py  OM-35 step 4: the 5 s I9 heartbeat to the ledger (runs/supervisor_heartbeat)
src/sl_supervisor/__main__.py   `python -m sl_supervisor` (compose service `sl-supervisor`, profile `events`)
src/sl_supervisor/supervisor.py dedupe, once-per-state-change alerts, HaltSink (Redis + OM-12 :halt), incidents, metrics
src/sl_supervisor/obs/          KG-13: OTel span per record continuing the Kafka `traceparent` (never tracestate/baggage),
                                consumer.lag / detection.delay histograms + events/alerts/missing_ns counters (fixed keys);
                                allowlist copy of the agent's (OM_17_KEYS parity-tested); off unless SL_OTLP_ENABLED=true
```
Commands: `make test-supervisor` · `make up PROFILES="core app events"` (`make up` passes LEDGER_KAFKA_BOOTSTRAP=kafka:29092 with events, which the ledger's watch needs)
- Alert once per state change (the PoC's repeat-alert defect); every invariant has true-positive AND false-alarm tests.
- Thresholds tuned on dev only; frozen before KG-18.
- Halt signing: no hand-written Ed25519. `JwkSigner` (halt_http.py) signs with `cryptography==51.0.1` (pinned under ADR-014 Addendum G, OM-38: the uv.lock version, before it cleared the 14-day rule) from `SL_SUPERVISOR_JWK_PATH`. A missing or unusable key gives `UnavailableSigner`, so halts fail closed (HALT_UNAVAILABLE incident, offset not committed, service stops → supervisor_gap) and I9 stays NOT_EVALUATED.
- I9 heartbeat (OM-35 step 4, heartbeat.py): every 5 s, POST `{SL_LEDGER_SUPERVISOR_URL}/supervisor/v1/heartbeat` with the `ledger-supervisor` token. `i9_mode` is live only while the I9 reader is available and no mutation went unchecked since the last beat. A failed POST is logged, never fatal: the ledger reads a missed beat as not live after 15 s (fail closed).
- I9 reads OM-34's posted-lines route (#175, contracts 2.21.0) via `HttpLedgerReader` (`SL_LEDGER_SUPERVISOR_URL`, supervisor realm, token audience `ledger-supervisor`, `ns` from the record's sl-ns header). 200 → lines (decimal strings; `account_code == "1900"` exactly, sides D/C); 403 and other refusals → None → I9 fail-closed alarm (the route never answers 404); 422 → LedgerRequestInvalid; 503 / transport / redirect → retried, then LedgerUnavailable (record unacked, service stops). The reader's `available` is decided once at start-up (a signer must mint a token then), so until 2026-12-18 I9 stays NOT_EVALUATED (no status, `i9_not_evaluated` counted); I10–I12 are live. A signer that fails after start-up raises SignerUnavailable out of the read (record unacked, service stops), never a silent skip. A 200 is off-shape (→ LedgerUnavailable) if `lines` is empty, any of ns/run_id/transaction_id differs from the request, a cash line lacks a currency in the enum, or a decimal falls outside the schema pattern (no NaN/Infinity/exponent). A refusal logs `om34_refused` with the typed error `code` (never the token). I9 is cash 1900 only (ADR-016).

## Decisions recorded (review #183)
- **Missing `sl-ns` = stop + alert, no DLQ (Kunal, #126/#183).** A record without its namespace header records an
  alert + `MISSING_NS` incident, commits nothing and stops the service. Fixing the producer and restarting is an
  operator action; until then monitor/full runs are `supervisor_gap` and excluded (Addendum B/D). Proposed for an
  ADR-014 Addendum D note.
- **Restart rebuilds state** by replaying `ledger.events` from offset 0 up to the group's committed offsets
  (`Supervisor.replay`: state only, no alert/halt/incident). A log truncated by retention or a stalled history read
  stops the service with `REPLAY_ERROR` rather than rebuilding partially.
- **Halt POST never follows a redirect** (3xx = HaltUnavailable; the bearer is never forwarded), and `ns`/`run_id`
  must be canonical UUIDs before a URL is built.
- **I9 NOT_EVALUATED is explicit**: the service refuses to start unless `SL_SUPERVISOR_I9=not_evaluated` (compose
  sets it), prints the label at start, counts `i9_not_evaluated` and logs one structured record per affected run_id.
  KG-15 follow-up: treat monitor/full units run while the supervisor is in this mode as EXPLORATORY for I9.
- **Kafka client errors** outside processing (start, poll, commit) stop with `KAFKA_ERROR`; any unexpected error exits
  3 with a structured line, never a traceback exit 1.
