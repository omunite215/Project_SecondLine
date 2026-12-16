"""KG-10 bake-off driver (docs/plans/evidence/KG-10-bakeoff/PROTOCOL.md, committed before any run).

- `select`: the protocol's fixed scenario rule → scenarios.txt (dev split only; KG-09 few-shot sources and any KG-17
  pilot list excluded). The KG-17 pilot draw refuses until this list exists, so it is written first.
- `configs`: one KG-15 campaign config per candidate profile: one llm arm, controls off, 3 repeats, pinned to the
  profile's sha256. The KG-15 runner does the runs, with infrastructure-only retries.
- `results`: the protocol's measures per model and its selection rule → results.md. Feasibility and cost only.

Selection is on feasibility and cost, never on the experiment's outcomes.
"""
