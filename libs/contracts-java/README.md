# Contracts library for Java (`libs/contracts-java`)

This shared Java library is how the ledger and the gateway use the contracts in `packages/contracts`. It provides:

- schema validation,
- RFC 8785 canonical JSON (JCS),
- `sha256:` digests and the ADR-011 action digest that binds an approval to an action,
- a few hand-written records and generated enums.

It sits below the tool boundary and is used by the components that authorize (gateway) and validate/commit (ledger). The schemas in `packages/contracts` are the source of truth, and this library **never redefines a shape**.

**Owner:** Om for the code; the shapes belong to both Om and Kunal.

## Status

Built, with tests in this folder:

- `SchemaRegistry`, `CanonicalJson`, `Digests` and `ActionDigest`,
- the `ProposedAction`, `EvidenceRef` and `ErrorResponse` records, pinned to the schemas by `RecordParityTest`,
- generated enums.

The Java action digest must match the Python-computed golden vectors.

## Layout

| path | what it does |
|---|---|
| `src/main/java/com/secondline/contracts/SchemaRegistry` | JSON Schema 2020-12 validation from a classpath copy of the schemas; no network; unknown schema throws |
| `…/CanonicalJson` | RFC 8785 JCS, integers only (abs value ≤ 2^53−1); strict parse, duplicate keys rejected |
| `…/Digests`, `…/ActionDigest` | `sha256:<hex>`; ADR-011 digest over `x-action-digest.include` in `actions/proposed_action.schema.json` |
| `…/Contracts.MAPPER` | strict Jackson mapper (unknown fields fail) |
| `src/generated/java/` | **generated** enums (`ErrorCode`, `ReasonCode`, `ActionType`, `Decision`); never edit by hand |
| build resources | every unprivileged `*.schema.json` + `errors.json`; `x-privileged` schemas are excluded; truth keys only as sha256 digests |

## Build and test

Prerequisites: Java 21 (Gradle wrapper in the repo root).

```bash
./gradlew :libs:contracts-java:test     # unit tests, parity tests, golden digest vectors
make codegen-java                       # regenerate the enums (output is committed; CI fails on a diff)
make contracts-check                    # the Python-side check over the same schemas + examples
```

Tests read `packages/contracts/examples` directly, the same files `make contracts-check` reads, so the Java and Python validators must agree.

## Key interfaces

- Source schemas: `packages/contracts/**/*.schema.json`, `packages/contracts/errors.json`.
- Golden vectors: `packages/contracts/test-vectors/action_digest.json`.
- **Truth isolation (golden rule 4):** schemas flagged `x-privileged` (truth, attack packs) never ship in the Java artifact. The canary pattern is rewritten so that no marker bytes ship. The ledger's truth-key denylist is shipped only as digests (`contracts/denylist/truth-keys.sha256`).
- Money and quantities stay decimal strings in JSON. JCS here accepts integers only, never floats.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md)
- Contract rules: `.claude/rules/contracts.md` · contracts package: [../../packages/contracts/README.md](../../packages/contracts/README.md)
- ADR-011 (approval digest) is adopted in spec §25: [decision register](../../docs/adr/README.md)
