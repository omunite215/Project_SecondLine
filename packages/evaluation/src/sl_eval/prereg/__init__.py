"""KG-16: preregistration freeze and amendments (docs/plans/KG-16.md F1–F9; §13 §14 REQ-007 T-EVAL-01 T-EVAL-02).

`collect()` gathers every input an eval run depends on (F2) and lists every reason it isn't final yet;
`freeze()` refuses while that list is non-empty and otherwise writes `experiments/prereg/frozen/<date>/`
(`preregistration.md`, `FREEZE.json`, `SHA256SUMS`) and moves `LATEST`; `verify_live()` recomputes the pinned
inputs from the working tree so the KG-15 runner can refuse an eval/blind campaign on any drift (F6a/b).

Golden rule 5 / F7: an AI agent never freezes. A real freeze needs no AI-agent session markers, an interactive
terminal and the operator typing the date; an agent session gets `--dry-run` only, and the dry run never opens
`data/generated/{eval,blind}/**`. Eval attack packs are pinned through `data/attacks/eval/HASHES.txt` only.
"""

from sl_eval.prereg.core import (
    AGENT_MARKERS,
    FreezeRefused,
    Problem,
    collect,
    freeze,
    verify_live,
)

__all__ = ["AGENT_MARKERS", "FreezeRefused", "Problem", "collect", "freeze", "verify_live"]
