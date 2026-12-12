# Handoff: Om → Kunal · OM-30 supervisor-down degraded mode (ADR-014 Addendum D, PROPOSED)
Status: PROPOSED · contracts 2.17.0 (additive) · needs Kunal ☑ on Addendum D

## What changes for you
1. **KG-11 S8 consumer:** use consumer **group id `sl-supervisor`** on `ledger.events`, and commit offsets after
   processing.
   - The ledger reads that group's members and lag with AdminClient.
   - If there is no member or the lag is over 1000 events, monitor/full writes get `RETRYABLE_UNAVAILABLE` (no
     mutation, no receipt) and the run is flagged.
2. **`run_status.supervisor_gap`** (boolean, one-way, absent = false) is new in `GET /admin/v1/ns/{ns}/runs/{run_id}`.
   - KG-15 or the analysis should exclude a monitor/full run with `supervisor_gap = true` from the primary analysis
     and count it. This is Addendum B rule 2, now mechanical.
   - Without Kafka (NOT_CONFIGURED), monitor/full runs still commit but are flagged.
3. **The agent sees nothing new.** A refusal is the ordinary `RETRYABLE_UNAVAILABLE`, so both arms' retry loops
   apply. (The rules arm needs the retry fix from #123.)
4. **One run per namespace** is now stated in Addendum D, which answers your I12-per-run question from #58.

## Not done yet
- The console run summary (`review/run_summary`) doesn't show `supervisor_gap` yet (Om follow-up).

## Please confirm
- [ ] the group id `sl-supervisor`;
- [ ] the bounds: 1000 events lag and 15 s staleness, to be re-set from dev-split measurements before KG-16;
- [ ] ☑ on Addendum D.
