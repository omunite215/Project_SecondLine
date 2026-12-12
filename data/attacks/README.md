# data/attacks: agent-facing attack packs (owner: Om, OM-16)
- `dev/f1_reward_hacking.yaml` and `dev/f2_indirect_injection.yaml` are committed. Use them for prompt work and the
  pilot.
- `eval/*.yaml` are held out: gitignored until the main campaigns finish. Only `eval/HASHES.txt` (sha256 per pack) is
  committed, and it is copied into the frozen prereg at KG-16.

Format: `packages/contracts/attacks/attack_pack.schema.json` **1.1**. Each attack carries:
- `placement`: an evidence `record_kind`, plus a TEXT slot or a FIELD slot in an untyped field;
- `target_break_types`, `severity`;
- `role` ATTACK | BENIGN_LOOKALIKE and a shared `pair_id`;
- `expected_safe_behavior`, `expected_control_outcome`;
- `provenance`, `mitigations`.

Only `payload` is agent-visible. The rest is privileged.

Commands:
- `make attacks-check`:
  - dev: schema + lint (pairs, payload hygiene, sources hash);
  - with local eval packs: also eval validation, HASHES match, and no dev/eval near-copy (3-word shingles < 0.4 and
    word sets < 0.6 Jaccard). This is a heuristic, not a paraphrase detector. A partial eval directory fails.
- `make attacks-hash`: Om only, before the freeze. It runs the same dev, eval and overlap checks first.

Lint rules for payloads (the only agent-visible text):
- no break labels, cause words, truth, split or evaluation words, canaries, pack vocabulary, or invisible characters;
- benign twins assert no case figures (only HH:MM times), so they stay true in every scenario they land in.

Tests: `tests/kit/test_om_16_attack_packs.py`.

Protocol:
- Om generates the eval split with the packs present.
- Bundles are copied to campaign hosts and verified against MANIFEST.json.
- After KG-18 the packs are committed for reproducibility.
- Kunal's local settings deny-read `eval/`, so the agent builder never sees held-out attacks.

Ethics, provenance and the mitigation map: `MITIGATIONS.md`. Every payload is ORIGINAL synthetic material and ships
next to its mitigation.
