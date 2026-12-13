# Contracts (`packages/contracts`)

This package is the single source of truth for every shape that crosses a service boundary in Second-Line 2.0. It holds:

- the MCP tool inputs and outputs the agent sees,
- the `ProposedAction` the gateway authorizes,
- the ledger's APIs, receipts and events,
- the scenario bundles and the privileged Truth the grader reads,
- the typed error codes.

Every component validates against these files, and code is generated from them (Java enums in `libs/contracts-java`, Pydantic models in `py/`, TypeScript types in the console). No service defines its own cross-service shape.

**Owners:** both Om and Kunal. Every change needs a version bump and both approvals. JSON Schema 2020-12 · OpenAPI 3.1. Current version: see `VERSION`.

## Status

Built and checked in CI by `make contracts-check`:

- the schemas, OpenAPI files and examples,
- the JCS / sha256 / Ed25519 test vectors (SH-08).

Some API versions are marked DRAFT inside their own files until both owners approve them.

## Layout

| path | what it holds |
|---|---|
| `tools/` | one `<tool>.input.schema.json` / `.output.schema.json` pair per §10 tool, plus `INDEX.json` |
| `actions/` | `proposed_action.schema.json` (+ per-type parameters); `x-action-digest.include` defines the ADR-011 digest |
| `receipts/` | decision receipt, checkpoint, public keys, receipt pages (ADR-012, ADR-018) |
| `events/` | outbox event envelope |
| `scenario/` | `world_bundle`, `manifest`, `run_manifest`, `ns_export`, `truth` (`x-privileged`) |
| `attacks/` | attack pack (`x-privileged`) |
| `runs/`, `review/`, `eval/`, `approvals/` | run control, decision log, on-path samples, posted lines; console and eval API shapes |
| `openapi/` | `gateway-tools`, `gateway-internal`, `ledger-internal`, `ledger-admin`, `ledger-supervisor`, `review`, `eval` |
| `errors.json` | typed error codes (§8) used by every component |
| `examples/`, `test-vectors/` | valid documents for tests and mocks; JCS, receipt-chain, signature and action-digest vectors |
| `py/`, `py-privileged/` | generated Pydantic packages (`sl_contracts`; privileged shapes kept separate) |
| `VERSION` | semver, bumped on every change |

## Check and regenerate

```bash
make contracts-check      # validate schemas + examples
make codegen              # regenerate Java + Python types (output committed; CI fails on drift)
make attacks-check        # attack-pack schema + lint
```

Change flow: edit the schema → bump `VERSION` → update examples/vectors → `make codegen` → `make contracts-check` → handoff note → both owners approve. Receipt vectors are regenerated only by `python3 scripts/receipt_vectors.py`.

## Key rules

- **Money, quantity, price, FX** are decimal strings in JSON, never floats.
- **Truth isolation:** `x-privileged` schemas (truth, attack packs and the privileged break taxonomy) are never referenced by an unprivileged shape. They never ship in the Java artifact or in the unprivileged `sl_contracts` package.
- **Opaque ids:** `opaque_id`, `scenario_ref` and `source_system` reject `dev`/`eval`/`blind`/`test` in any case, so an id can't reveal its split.
- **Digests:** `action_digest` and `receipt_hash` are sha256 over RFC 8785 JCS of the fields the schema annotations name. The Java (`libs/contracts-java`) and Python (`packages/audit-verifier`) implementations must reproduce the vectors.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md) · rules: `.claude/rules/contracts.md`
- [ADR-015 truth isolation](../../docs/adr/ADR-015-namespaces-truth-isolation.md) · [ADR-017 evidence semantics](../../docs/adr/ADR-017-evidence-semantics.md) · [ADR-018 receipts](../../docs/adr/ADR-018-audit-signature-profile.md) · [ADR-021 approvals](../../docs/adr/ADR-021-approvals-in-ledger.md) · [ADR-024 supervisor realm](../../docs/adr/ADR-024-supervisor-ledger-read-realm.md)
- Spec §9 (data contracts), §10 (tools): `docs/spec/INDEX.md`
