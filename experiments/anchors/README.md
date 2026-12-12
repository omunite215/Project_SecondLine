# Receipt-chain anchors (OM-14, ADR-018)
The ledger writes each signed checkpoint here as `<run_id>/<count>.json` (compose mounts this dir at `/anchors`).
Commit a campaign's anchors (or their sha256 in the run manifest) with its results: that puts history before the
checkpoint out of reach of a later privileged rewrite (ADR-018 A3). Synthetic data only; no secrets live here.
