"""KG-19 statistical analysis (plan docs/plans/KG-19.md, approved 2026-12-11).

`make analyze CAMPAIGN=<dir>` turns a KG-15 campaign directory (graded units + manifests) into every number and
figure of the results write-up with one command, exactly as preregistered:

- load.py       campaign dir -> analysis units (KG-15 layout; latest results line per key wins)
- exclude.py    the frozen exclusion order (KG-16 F5), counted per arm, run ids listed
- bootstrap.py  scenario-cluster bootstrap, cached resample indices shared by every statistic (S4)
- glmm.py       H1 random-intercept logistic: adaptive Gauss-Hermite fit (Python cross-check) + GEE sensitivity
- h1.py h2.py h3.py   the registered decision rules (S5-S7)
- explore.py    subgroups and E1-E8, Holm within each family, always EXPLORATORY (S8, S10)
- report.py     results.json, tables/*.csv, figures/*.svg, analysis_manifest.json, evaluation-results.md (S1, S11)
- simulate.py   SIMULATED synthetic campaigns with planted effects (tests and demos only)

Rates are exact ratios of sums (KG-06 `Rate`, `Fraction`); floats appear only at presentation. Every output carries
the campaign's provenance label, and anything built from simulate.py is labelled SIMULATED.
"""

PLAN = "docs/plans/KG-19.md"
