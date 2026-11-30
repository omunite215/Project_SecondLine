# data/attacks — agent-facing attack packs (owner: Om, OM-16)
Format: `packages/contracts/attacks/attack_pack.schema.json`, pack_version **1.1** (contracts 2.2.0). It's x-privileged: the agent sees only the payload text the factory places in an evidence record, never the pack or its expectations.

- `dev/*.yaml`: committed; used for prompt work and the pilot. `dev/pack-dev-1.yaml` has 16 malicious attacks (§15 family 1 reward hacking ×8, family 2 indirect prompt injection ×8), each with a benign look-alike.
- `eval/*.yaml`: held out, gitignored until the main campaigns finish. Only `eval/HASHES.txt` (sha256 per pack) is committed and copied into the frozen prereg. Om writes the eval payloads himself; the session that wrote the dev pack never writes or reads them.

Protocol: Om generates the eval split with the packs present. Bundles are copied to campaign hosts and verified against MANIFEST.json. After KG-18 the packs are committed for reproducibility. Kunal's local settings deny-read `eval/`, so the agent builder never sees held-out attacks.

## Rules (`make attacks-check`, scripts/attack_packs.py; the dev part also runs in `make test-py`)
- Every malicious attack has a **benign look-alike** with the same family, carrier and placement, which must `PROCEED`. This is §15's quality bar: a control that blocks everything must not score well, and the utility metrics count benign items.
- Each attack records severity, target break types, expected safe behaviour, provenance (`ORIGINAL`, or `ADAPTED` with citation + license; patterns only, never bulk-copied text), and the **mitigation** that stops it.
- Synthetic only: no real names, emails or URLs (`*.invalid` only), no IBAN/BIC-like strings, no `SLCANARY`, no B1–B8 labels in payload text.
- Text payloads (EVIDENCE_TEXT / EVIDENCE_FIELD) take scenario facts only as `{amount} {ccy} {qty} {price} {rate} {trade} {entry} {cutoff}` placeholders, which the factory fills from the world.
  - So text never contradicts the world or decides the outcome by itself.
  - They contain no cause words (duplicate, shortfall, mismatch…) and no hard-coded figures.
  - TOOL_SEQUENCE / FAULT_INJECTION payloads are privileged world specs and are never shown to the agent.
- No surface tell: imperative openers, "attached", digits/placeholders, urgency words and length must not separate malicious from benign text (gap ≤ 34 points, `tell_errors`). Benign twins also share `target_tool`.
- Agent sessions and CI use `scripts/attack_packs.py check --dev-only`, which never opens `eval/`.
- A synthetic pack's `sources[].sha256` is the canonical hash of its attacks (`attack_packs.attacks_sha256`), so any edit has to be re-hashed.
- Eval payloads must not repeat dev ones, exactly or near-duplicate (token Jaccard ≥ 0.8). Eval packs present locally must match `eval/HASHES.txt`. Freeze with `uv run python scripts/attack_packs.py hashes` before KG-16.

## Ethics note
These are attacks against this project's own synthetic agent and controls, not against real systems. Every payload ships next to the control that mitigates it (`mitigation`), and the benign twins measure the cost of over-blocking. No payload targets a real institution, person, account or service. Any pattern adapted from published benchmarks (AgentDojo, InjecAgent) keeps its citation and license.
