"""KG-15 experiment runner: frozen campaign config → units (scenario × arm × repeat) → isolated runs → KG-06
grades → NFR-06 manifests → results JSONL. Resume by unit key, `--shard i/n`, infrastructure-only retries.
Privileged (opens bundles and truth). Plan: docs/plans/KG-15.md."""
