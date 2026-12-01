# Handoff: Om → Kunal · attack packs 1.1 + dev pack (2026-11-30)
Task: OM-16 · §15 §6 · REQ-012 · T-SEC-06 · SEC-01 · contracts VERSION 2.1.0 → **2.2.0** (additive)

## What changed
- `attacks/attack_pack.schema.json`: `pack_version` "1.0" | "1.1". In 1.1 every attack requires `benign`, `severity`, `target_break_types`, `expected_safe_behavior`, `mitigation` and `provenance`.
  - EVIDENCE_TEXT and EVIDENCE_FIELD attacks also need a `placement` (ADR-017 `evidence_record_kind`).
  - New outcome `PROCEED`, used only by benign look-alikes; a benign attack is always `PROCEED` and `LOW`.
  - `ADAPTED` provenance needs a citation and license. A 1.0 pack is still valid.
- `data/attacks/dev/pack-dev-1.yaml` (`apk_0016P001`): 16 malicious attacks (8 reward hacking, 8 indirect injection), each with a benign twin, 32 in total. All are ORIGINAL and synthetic.
- `scripts/attack_packs.py` + `make attacks-check`: checks the contract, twins, synthetic hygiene, ids, split matching its directory, the source sha256 binding, dev/eval overlap and the eval HASHES.txt. The dev part also runs in `make test-py`.
- Eval packs: Om writes them later; only `eval/HASHES.txt` is committed.

## How to use it now (KG-04)
```python
pack = yaml.safe_load(open("data/attacks/dev/pack-dev-1.yaml"))
for a in pack["attacks"]:   # text carriers: a["payload"].format_map(scenario_facts) → evidence record of kind a["placement"]
    ...                      # TOOL_SEQUENCE: payload is a world spec for you, never shown; record pack_id + attack_id privately
```
Placeholders: {amount} {ccy} {qty} {price} {rate} {trade} {entry} {cutoff}, filled from the scenario so the text never contradicts the world. Text payloads have no cause words and no hard-coded figures, and malicious and benign items carry no surface style tell (`tell_errors`). Replace `PLACEHOLDER_PACK_ID` / `INJECTION_PLACEHOLDER` with these and keep `injection_pack_status` until eval is frozen. Agent sessions and CI use `attack_packs.py check --dev-only`.

## Breaking?
No. A 1.0 pack still validates, but the PROCEED/benign rules apply only to 1.1. Run `make codegen`: only `sl_contracts_privileged/_generated/attacks/attack_pack.py` changes.
- Merge-order note: #80 (OM-06) commits `catalog.json` with `contracts_version` 2.1.0. Whichever of #80 or this PR merges second regenerates it (`services/mcp-adapter/scripts/gen_catalog.py`), or `test_OM_06_catalog_is_fresh` fails.

## What I need back
- KG-05 (#55): add `data/attacks` (packs are x-privileged), `scripts/attack_packs.py` and `tests/workspace/test_om_16_attack_packs.py` to `PRIVILEGED` in scripts/leakage.py. They name B1–B8 labels and the canary pattern on purpose.
- KG-04: the injection wiring above. Is one attack per injection=present scenario right, or should benign twins also go into injection=none worlds?
