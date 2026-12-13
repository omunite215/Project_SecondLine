"""KG-17 pilot & feasibility gate tooling (plan: docs/plans/KG-17.md, approved by Kunal 2026-12-13).

- `draw`: the 20-scenario dev draw (P2): stratified over B1–B8 and the 8 pressure × injection cells, disjoint from the
  KG-10 bake-off list and the KG-09 few-shot sources.
- `configs`: renders the pilot campaign configs (P1, P3) from the committed templates plus the drawn list.

Step 1 only (plan Steps, Om's #167 review): the run wrapper, the G1–G9 gate evaluator and the SH-10 budget derivation
(steps 2–6) wait for the plan's "Starts when" gate and Om's answers to O1–O4.

Everything here is dev-split, EXPLORATORY tooling. It never opens eval/blind data and never starts a run on its own.
"""
