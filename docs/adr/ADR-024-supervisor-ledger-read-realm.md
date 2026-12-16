# ADR-024: Supervisor read realm on the ledger (I9 posted lines)
Status: ACCEPTED (om ☑ 2026-12-15, kunal ☑ 2026-12-13; OM-34 PR #175, built and merged)
Date: 2026-12-12 · Resolves: §11 I9 data path, §12 supervisor inputs · Tasks affected: OM-34, KG-12 (supervisor), SH-07

## Context
The async supervisor checks I9 ("an agent posting to suspense 1900 must be visible") from the outbox events. The
event carries `ledger_transaction_id` = the LAST entry a handler posted; a BookingCorrection posts several cash and
securities entries, so the supervisor cannot see every line of one action from the event alone. Today the ledger has
three realms (`/internal/**` gateway JWT, `/admin/**` operator, `/review/**` reviewers). None fits a detective,
read-only consumer: the gateway token is the agent's write path, the operator token can create/retire namespaces,
and reviewer tokens are for humans.

## Options
1. **Reuse the gateway realm** (supervisor calls through the gateway). Puts a detective control on the agent's
   PEP path and needs a new gateway route + policy; the supervisor would hold write-path reachability.
2. **Operator token for the supervisor.** One shared secret that can also mutate namespaces; violates least privilege.
3. **A new `/supervisor/**` realm on the ledger**, GET only, verifying the supervisor's existing Ed25519 service key
   (public half) with its own audience. Chosen.

## Decision
- New chain `/supervisor/**` (order 5, before the catch-all). Only `GET /supervisor/v1/**` with a valid supervisor
  token; every other method, path or credential → 403 PERMISSION_DENIED. No token reaches another realm.
- Token: EdDSA, `typ sl-svc+jwt`, `iss secondline-supervisor`, `sub supervisor`, **`aud ledger-supervisor`**
  (distinct from the gateway's `gateway-internal`, so a token minted for one service is refused by the other),
  30 s skew, ≤ 5 min lifetime, kid must match the configured public JWK. No ns claim: the supervisor watches all runs;
  every route still scopes the read to one `{ns}` and `{run_id}`.
- Key: `LEDGER_SUPERVISOR_JWK_PATH` (public half, the same `secrets/supervisor-service.pub.jwk` the gateway mounts).
  Unset = the realm admits nobody (the ledger still starts: the supervisor is optional outside `events`). A set but
  unreadable, private, non-Ed25519 or kid-less key = no start.
- Route (OM-34 Task 3): `GET /supervisor/v1/ns/{ns}/runs/{run_id}/transactions/{transaction_id}/lines`, contract in
  `packages/contracts/openapi/ledger-supervisor.yaml`. Unresolved ids → 403 (ledger "never 404" rule), malformed → 422.
- Responses carry ledger rows only (no truth fields, no root-cause labels; REQ-006).

## Consequences
- Kunal's supervisor signer mints a second token with `aud ledger-supervisor` (KG-12).
- Compose mounts the public key into the ledger read-only; `make up` already checks the file (gateway uses it).
- A compromised supervisor key can read posted lines of any run but cannot mutate anything (GET only).

## Verification
`T_SEC_01_LedgerRealmsTest` OM_34_* (realm isolation, read-only, wrong aud refused) ·
`OM_34_SupervisorTokenVerifierTest` (claims, kid, lifetime, skew, private key refused) · OM-34 Task 3 route tests.

## Addendum A (OM-35, ACCEPTED 2026-12-16 — om ☑ kunal ☑ (via Claude on Kunal's instruction); plan docs/plans/OM-35.md): one non-financial write, the I9 heartbeat
- **Problem (#193).** The runner can only *declare* `supervisor_i9`; nothing observes whether the supervisor actually
  evaluated I9 during a run, so confirmatory monitor/full campaigns are refused.
- **Decision.** The supervisor realm gains exactly one write: `POST /supervisor/v1/heartbeat`, with the same key and
  `aud ledger-supervisor`, and body `runs/supervisor_heartbeat.schema.json` (`i9_mode: live | not_evaluated`).
  - It updates only the ledger's in-memory I9 reading: no table row of financial state, no receipt, no outbox event.
  - Every other supervisor route stays GET-only. The realm stays read-only for ledger data.
  - The supervisor sends `live` only while I9 is actually evaluated: reader available, `SL_SUPERVISOR_I9` not the
    `not_evaluated` label, and no I9 fetch failed or timed out since the previous heartbeat (review #201). Idle is `live`.
  - 204 on success; a typed 403 for any other realm or no token; a typed 422 for an off-schema body.
- **Trust.** This is self-report by an authenticated, honest-but-fallible detective. It catches a mis-configured,
  stalled or crashed supervisor, not a malicious one: a malicious supervisor could skip I9 anyway. A compromised key can
  now also claim `live`; the damage is bounded by ADR-014 Addendum E, whose flag is one-way, so a forged `live` can't
  clear an earlier gap. It can, however, *hide* any gap during which it keeps sending `live`, including one that starts
  after the last flag-free commit: the end-check reads the same cached heartbeat, so it does not catch that either.
  Accepted, because it is the malicious-supervisor case this trust model already excludes.
- **Verification (planned):** `OM_35_heartbeat_realm_matrix_S8_REQ_008` (realm isolation, nothing written to
  financial tables).
