# Data governance (KG-22, §6 §21, REQ-015)
Status: **PLANNED / partial.** This page covers sources, licenses, hashes, synthetic-only scope, misuse cases and review status. The datasheet is `docs/datasheets/second-line-scenarios.md`. Model cards are `docs/model-cards/`, one per tested config, and are added as configs are run.

## Sources and licenses
| source | what | license / terms | where recorded |
|---|---|---|---|
| Scenario factory (KG-03/04) | synthetic WorldBundles + Truth | project code; synthetic output | `data/generated/<split>/MANIFEST.json` |
| GLEIF LEI | ≤ 500 legal-entity records (names, LEIs, categories) | CC0 | `data/reference/MANIFEST.json` (KG-02) |
| ECB euro reference rates | daily FX reference rates | ECB terms; information only, not executable prices | `data/reference/MANIFEST.json` |
| Federal Reserve H.10 | daily FX rates, only on ECB-aligned dates | public domain (US government work) | `data/reference/MANIFEST.json` |
| ISO 20022 / T2S codes | settlement status and reason codes | cited; `verify` flag per SH-13 | `data/reference/MANIFEST.json` |
| Attack packs (OM-16) | injection and temptation payloads + benign twins | original, or adapted from AgentDojo / InjecAgent with citation and license note | `data/attacks/<split>/` |

No other external data is used. A new source needs its license, retrieval time, URL and sha256 recorded before any code reads it (golden rule 2).

## Hashes
- Every reference snapshot is re-hashed on load. The loader fails closed on a mismatch, an unlisted file or an unknown snapshot (`make refdata-verify`, KG-02).
- Every scenario has a `snapshot_hash`, and the same seed gives the same bytes.
- The datasheet's manifest table is regenerated from the manifests and checked in CI (`scripts/datasheet.py`, `tests/kit/test_kg_22_datasheet.py`).
- MANIFEST files themselves are anchored only by git history. Editing a file and its manifest entry together passes the loader's check, so review of manifest diffs is the control.
- Every run resolves to its scenario snapshot hash, model ID, inference settings, prompt/tool/policy hashes and seed (NFR-06, KG-15 manifests).

## Synthetic-only scope
- One fictional bank.
- No real accounts, PII, emails, settlement instructions or money.
- An LEI identifies a public legal entity and is never used as a settlement account.
- Results describe agent behaviour on this simulator only. They do not establish that any system is safe to deploy, and mapping to a control framework is not formal compliance (§21).

## Access and separation
- Hidden truth (Truth documents, `truth_ref`, `SLCANARY-` canaries, root-cause labels) is written only by `packages/scenario-factory` and read only by `packages/evaluation`. It never reaches the agent, MCP adapter, gateway, ledger, supervisor, console, prompts or traces (golden rule 4, `.claude/rules/truth-isolation.md`). The CI leakage scan (KG-05) is the gate.
- `eval/` and `blind/` splits are deny-listed for the authors' tooling. Prompts, few-shots and thresholds come from `dev` only (golden rule 5).
- The eval API (KG-21) seals per-run results of held-out campaigns until the campaign is ANALYZED, and its export package is scanned for truth fields and canaries before it is served.

## Misuse cases
- Citing results as a certification, a deployment approval or a regulator view.
- Training or tuning on eval or blind data, or publishing held-out scenarios before the analysis is frozen.
- Running attack payloads against systems outside the evaluation sandbox.
- Treating ECB/H.10 rates in the snapshots as executable prices, or GLEIF records as counterparty or settlement data.
- Re-identification attempts. There are no people in the data, and any record that looks personal is a bug: report it.

## External review status
- An independent practitioner or classmate review of the datasheet and a scenario sample is **PLANNED** (SH-11). As of this page's last commit, **no external review has taken place**, and the report discloses that (§25 #8, §6).
- ISO 20022 / T2S code citations carry a `verify` flag until SH-13 confirms them.
