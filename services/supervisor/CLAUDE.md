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
src/sl_supervisor/__main__.py   `python -m sl_supervisor` (compose service `sl-supervisor`, profile `events`)
src/sl_supervisor/supervisor.py dedupe, once-per-state-change alerts, HaltSink (Redis + OM-12 :halt), incidents, metrics
src/sl_supervisor/obs/          KG-13: OTel span per record continuing the Kafka `traceparent` (never tracestate/baggage),
                                consumer.lag / detection.delay histograms + events/alerts/missing_ns counters (fixed keys);
                                allowlist copy of the agent's (OM_17_KEYS parity-tested); off unless SL_OTLP_ENABLED=true
```
Commands: `make test-supervisor` · `make up PROFILES="core app events"` (the ledger's watch also needs LEDGER_KAFKA_BOOTSTRAP=kafka:29092)
- Alert once per state change (the PoC's repeat-alert defect); every invariant has true-positive AND false-alarm tests.
- Thresholds tuned on dev only; frozen before KG-18.
- Halt signing: no hand-written Ed25519. Halts fail closed (HALT_UNAVAILABLE incident, offset not committed, service stops → supervisor_gap) until `cryptography` 51.0.1 (already in uv.lock) passes the 14-day release rule on 2026-12-18; then pin it as a supervisor dependency and add a JwkSigner reading SL_SUPERVISOR_JWK_PATH.
- I9 is NOT_EVALUATED (no status, `i9_not_evaluated` counted) until Om's OM-34 posted-lines route lands; I10–I12 are live.
