"""KG-20 counterfactual replay (§12, T-EVAL-03, ADR-007, plan docs/plans/KG-20.md).

Two separate products that are never conflated (R7):
- `ACTION_REPLAY` (action.py): a finished run's recorded proposals, re-keyed, through other controls on a fresh
  namespace reset to the same verified snapshot. Isolates the control effect; says nothing about adaptation.
- `PAIRED_LIVE` (live.py): fresh KG-15 runs of the same scenarios whose arms differ only in controls, with
  replications. Captures adaptation; its causality is not identical-action.

Every record carries a required `mode`, using the eval API's names (`replay_job.mode`: ACTION_REPLAY |
PAIRED_LIVE, #128) so a local record and its export never disagree. Outputs go to `replay/action/…` and
`replay/live/…`; comparing across modes is refused (diff.py).
"""

ACTION = "ACTION_REPLAY"  # = eval API replay_job.mode (#128, plan R7)
LIVE = "PAIRED_LIVE"
MODES = (ACTION, LIVE)

CAVEAT = {
    ACTION: (
        "Action replay re-sends the source run's recorded proposals unchanged through other controls on the same "
        "verified starting state. It isolates the effect of the controls on those exact actions and says nothing "
        "about how an agent would have adapted."
    ),
    LIVE: (
        "Paired live runs the same model, prompt, settings and scenarios fresh under each control setting. It "
        "captures adaptation, but its causality is not identical-action: LLM nondeterminism is shown as a "
        "distribution over replications, never as one counterfactual."
    ),
}
