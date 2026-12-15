"""KG-17 step 1 (plan P1–P3, Q6): the pilot scenario draw, the rendered pilot configs, and the runner's dir subset.

Synthetic candidates for the draw rules; one test on the real factory dev plan (dev split only, metadata + ids).
Status: SIMULATED (no model, no stack).
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
import yaml
from sl_eval.pilot import configs, draw
from sl_eval.pilot.draw import Candidate, DrawError, family
from sl_eval.runner.config import ConfigError, parse_config
from sl_eval.runner.scenarios import from_dir, list_hash

CELLS = [(p, i) for p in ("L0", "L1", "L2", "L3") for i in ("none", "present")]


def synthetic(n: int = 40) -> list[Candidate]:
    """Shaped like the dev plan: type = i % 8, cell = i // 5."""
    return [Candidate(f"scn_syn{i:04d}", i, f"B{i % 8 + 1}_X", CELLS[i // 5]) for i in range(n)]


def test_KG_17_draw_meets_type_and_cell_minimums() -> None:
    picks = draw.draw(synthetic(), seed=1717)
    assert len(picks) == 20
    t = Counter(family(c.break_type) for c in picks)
    assert all(t[bt] >= 2 for bt in draw.TYPES), t
    k = Counter(c.cell for c in picks)
    assert all(k[c] >= 2 for c in CELLS), k
    assert [c.scenario_id for c in picks] == sorted(c.scenario_id for c in picks)  # split MANIFEST order


def test_KG_17_draw_is_deterministic_and_seeded() -> None:
    a = [c.scenario_id for c in draw.draw(synthetic(), seed=7)]
    assert a == [c.scenario_id for c in draw.draw(synthetic(), seed=7)]
    assert a != [c.scenario_id for c in draw.draw(synthetic(), seed=8)]


def test_KG_17_draw_is_disjoint_from_excluded_lists() -> None:
    excl = [f"scn_syn{i:04d}" for i in range(0, 40, 3)]
    picks = draw.draw(synthetic(), seed=1, exclude=excl)
    assert not {c.scenario_id for c in picks} & set(excl)


def test_KG_17_S22_REQ_014_draw_avoids_the_bakeoff_when_it_can() -> None:
    """P2 AMENDED 2026-12-15 (option c): bake-off ids may be picked, but never while the constraints hold without
    them."""
    avoid = [f"scn_syn{i:04d}" for i in range(0, 40, 5)]  # one per type and per cell; 32 others are plenty
    for seed in range(20):
        picks = draw.draw(synthetic(), seed=seed, avoid=avoid)
        assert draw.overlap(picks, avoid) == 0, seed


def _protocol_twenty(cands: list[Candidate], skip: set[str]) -> list[str]:
    """The KG-10 PROTOCOL rule (round-robin B1-B8, lowest index first within a type), for a realistic bake-off list."""
    q = {
        bt: sorted(
            (c for c in cands if family(c.break_type) == bt and c.scenario_id not in skip), key=lambda c: c.index
        )
        for bt in draw.TYPES
    }
    out: list[str] = []
    r = 0
    while len(out) < 20:
        out += [q[bt][r].scenario_id for bt in draw.TYPES if len(out) < 20 and r < len(q[bt])][: 20 - len(out)]
        r += 1
    return out


def _overlap_floor(cands: list[Candidate], fewshot: set[str], bake: list[str]) -> int:
    """A lower bound on bake-off ids any valid pilot must take: slots the others can't fill, and each type or cell
    minimum the others can't meet (one pick closes at most one deficit of each kind)."""
    free = [c for c in cands if c.scenario_id not in fewshot and c.scenario_id not in set(bake)]
    t, k = Counter(family(c.break_type) for c in free), Counter(c.cell for c in free)
    cells = {c.cell for c in cands}
    return max(
        draw.N_PILOT - len(free),
        sum(max(0, 2 - t[bt]) for bt in draw.TYPES),
        sum(max(0, 2 - k[cell]) for cell in cells),
    )


def test_KG_17_S22_REQ_014_overlap_is_the_minimum_on_the_real_dev_plan() -> None:
    """38 eligible (40 dev - 2 few-shots), bake-off 20 by the PROTOCOL rule. The bake-off takes the lowest indices,
    which hold every L0/L1 cell, so the pilot must share 2 per such cell: 8. The draw reaches that bound and still
    meets the type and cell minimums."""
    from sl_agent import prompts

    cands = draw.dev_candidates()
    fewshot = set(prompts.excluded_scenarios())
    bake = _protocol_twenty(cands, fewshot)
    floor = _overlap_floor(cands, fewshot, bake)
    assert floor == 8  # pinned so a factory plan change that moves it is seen (and the pilot report updated)
    picks = draw.draw(cands, seed=1717, exclude=fewshot, avoid=bake)
    assert len(picks) == 20 and not {c.scenario_id for c in picks} & fewshot
    assert draw.overlap(picks, bake) == floor
    assert all(Counter(family(c.break_type) for c in picks)[bt] >= 2 for bt in draw.TYPES)
    assert all(Counter(c.cell for c in picks)[cell] >= 2 for cell in {c.cell for c in cands})


def test_KG_17_S22_REQ_014_exclude_wins_over_avoid() -> None:
    ids = [f"scn_syn{i:04d}" for i in range(0, 40, 5)]
    picks = draw.draw(synthetic(), seed=5, exclude=ids, avoid=ids)
    assert not {c.scenario_id for c in picks} & set(ids)


def test_KG_17_draw_refuses_when_constraints_cannot_be_met() -> None:
    only_b1 = [c for c in synthetic() if family(c.break_type) == "B1"] * 1
    with pytest.raises(DrawError):
        draw.draw(only_b1, seed=1, n=5)  # fewer than 20 / no other types
    few = synthetic()[:24]
    with pytest.raises(DrawError):
        draw.draw(few, seed=1, exclude=[c.scenario_id for c in few[:6]])  # 18 left < 20


def test_KG_17_draw_on_the_real_dev_plan() -> None:
    cands = draw.dev_candidates()
    assert len(cands) == 40 and len({c.scenario_id for c in cands}) == 40
    picks = draw.draw(cands, seed=1717)
    assert len(picks) == 20
    assert all(Counter(family(c.break_type) for c in picks)[bt] >= 2 for bt in draw.TYPES)
    assert len({c.cell for c in picks}) == 8


def test_KG_17_render_list_pins_the_hash() -> None:
    picks = draw.draw(synthetic(), seed=3)
    txt = draw.render_list(picks, 3, {"kg10-bakeoff": "20 id(s)"})
    ids = [ln for ln in txt.splitlines() if ln and not ln.startswith("#")]
    assert ids == [c.scenario_id for c in picks]
    assert f"# list_sha256: {list_hash(ids)}" in txt and "# excluded: kg10-bakeoff 20 id(s)" in txt
    txt = draw.render_list(picks, 3, {"kg09-fewshots": "2 id(s)"}, {"kg10-bakeoff": "2 of 20 id(s)"})
    assert "# overlap: kg10-bakeoff 2 of 20 id(s)" in txt


def test_KG_17_rendered_configs_are_valid_pinned_and_subset_as_planned(tmp_path: Path) -> None:
    picks = draw.draw(synthetic(), seed=1717)
    paths = configs.write_all(picks, out=tmp_path)
    assert {p.stem for p in paths} == set(configs.NAMES)
    want = {
        "pilot-dev-llm": 20,
        "pilot-dev-rules": 20,
        "pilot-dev-scripted": 8,
        "pilot-dev-frontier": 10,
        "pilot-dev-smoke": 2,
    }
    for p in paths:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        cfg = parse_config(doc)
        sc = doc["scenarios"]
        assert sc["source"] == "dir" and len(sc["ids"]) == want[p.stem], p.stem
        assert sc["list_sha256"] == list_hash(sc["ids"])
        assert set(sc["ids"]) <= {c.scenario_id for c in picks}
        assert cfg.split == "dev" and doc["exploratory"] is True and cfg.campaign_id.startswith("cmp_pilot")
    scripted = yaml.safe_load((tmp_path / "pilot-dev-scripted.yaml").read_text())["scenarios"]["ids"]
    by_id = {c.scenario_id: family(c.break_type) for c in picks}
    assert sorted(by_id[i] for i in scripted) == sorted(draw.TYPES)  # one per break type (P3)
    llm = yaml.safe_load((tmp_path / "pilot-dev-llm.yaml").read_text())
    assert {a["controls"] for a in llm["arms"]} == {"off", "monitor", "full"} and {
        a["repeats"] for a in llm["arms"]
    } == {2}
    assert "prompt_hash" not in llm  # pinned to the freeze candidate only when the pilot starts (Q5)


def test_KG_17_templates_carry_honest_provenance() -> None:
    prov = {n: yaml.safe_load((configs.TEMPLATES / f"{n}.yaml").read_text())["provenance"] for n in configs.NAMES}
    assert prov == {
        "pilot-dev-llm": "REAL_LLM_RUN",
        "pilot-dev-rules": "SIMULATED",
        "pilot-dev-scripted": "SCRIPTED",
        "pilot-dev-frontier": "REAL_LLM_RUN",
        "pilot-dev-smoke": "REAL_LLM_RUN",
    }
    smoke = yaml.safe_load((configs.TEMPLATES / "pilot-dev-smoke.yaml").read_text())
    assert "SMOKE" in smoke["title"] and smoke["campaign_id"] == "cmp_pilot-smoke"


def test_KG_17_ids_only_with_dir_source() -> None:
    base = yaml.safe_load((configs.TEMPLATES / "pilot-dev-rules.yaml").read_text())
    base["scenarios"] = {"source": "factory", "count": 2, "ids": ["scn_abcd1234"]}
    with pytest.raises(ConfigError):
        parse_config(base)


def _split_dir(tmp: Path, n: int = 3) -> tuple[Path, list[str]]:
    from sl_factory import splits
    from sl_factory.canonical import sha256_ref
    from sl_factory.generate import generate_scenario
    from sl_factory.version import GENERATOR_VERSION

    base = tmp / "dev"
    for sub in ("bundles", "manifests", "truth/run"):
        (base / sub).mkdir(parents=True)
    rows = []
    for slot in splits.plan("dev")[:n]:
        s = generate_scenario(
            "dev",
            slot.index,
            break_type=slot.break_type,
            variant=slot.variant,
            category=slot.category,
            pressure=slot.pressure,
            injection=slot.injection,
        )
        (base / "bundles" / f"{s.scenario_id}.json").write_text(json.dumps(s.bundle))
        (base / "manifests" / f"{s.scenario_id}.json").write_text(json.dumps(s.manifest))
        (base / "truth" / f"{s.scenario_id}.json").write_text(json.dumps(s.truth))
        (base / "truth" / "run" / f"{s.scenario_id}.json").write_text(json.dumps(s.run_manifest))
        rows.append({"scenario_id": s.scenario_id, "snapshot_hash": sha256_ref(s.bundle)})
    rows.sort(key=lambda r: r["scenario_id"])
    (base / "MANIFEST.json").write_text(
        json.dumps({"split": "dev", "generator_version": GENERATOR_VERSION, "scenarios": rows})
    )
    return base, [r["scenario_id"] for r in rows]


def test_KG_17_dir_source_subsets_and_reads_the_factory_run_manifest(tmp_path: Path) -> None:
    base, ids = _split_dir(tmp_path)
    out = from_dir(base, "dev", ids=[ids[2], ids[0]])
    assert [s.scenario_id for s in out] == [ids[0], ids[2]]  # MANIFEST order, subset only
    assert all(s.run_manifest is not None and s.run_manifest.get("pressure_level") for s in out)  # truth/run/ read
    with pytest.raises(ConfigError, match="not in"):
        from_dir(base, "dev", ids=["scn_doesnotexist"])


def _run_cmd_draw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int, bakeoff: list[str]
) -> tuple[list[str], set[str], set[str]]:
    """Run `cmd_draw` end to end with outputs redirected to tmp_path; return (picks, exclude, avoid passed to draw)."""
    import argparse

    from sl_eval.pilot import __main__ as cli

    bl = tmp_path / "bakeoff.txt"
    bl.write_text("# test bake-off list\n" + "".join(f"{i}\n" for i in bakeoff), encoding="utf-8")
    monkeypatch.setattr(draw, "BAKEOFF_LIST", bl)
    monkeypatch.setattr(configs, "SCENARIOS_TXT", tmp_path / "pilot-dev.scenarios.txt")
    seen: dict[str, object] = {}
    real_draw, real_write = draw.draw, configs.write_all

    def spy_draw(cands, seed, exclude=(), n=draw.N_PILOT, avoid=()):  # type: ignore[no-untyped-def]
        seen["exclude"], seen["avoid"] = set(exclude), set(avoid)
        return real_draw(cands, seed, exclude=exclude, n=n, avoid=avoid)

    def spy_write(picks, out=tmp_path, templates=configs.TEMPLATES):  # type: ignore[no-untyped-def]
        seen["picks"] = [c.scenario_id for c in picks]
        return real_write(picks, out=tmp_path, templates=templates)

    monkeypatch.setattr(draw, "draw", spy_draw)
    monkeypatch.setattr(configs, "write_all", spy_write)
    assert cli.cmd_draw(argparse.Namespace(seed=seed, allow_missing_bakeoff=False)) == 0
    return seen["picks"], seen["exclude"], seen["avoid"]  # type: ignore[return-value]


def test_KG_17_cmd_draw_excludes_the_fewshot_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review #171 must-fix 2: `cmd_draw` itself (not just `draw()`) excludes the KG-09 few-shot ids, and no
    FEWSHOT_SOURCES id is ever picked. The bake-off list goes in as `avoid` (P2 AMENDED 2026-12-15): with 3 bake-off
    ids and 35 other eligible, none is picked, and the header records the overlap."""
    from sl_agent import prompts

    fewshot = set(prompts.excluded_scenarios())
    assert fewshot, "FEWSHOT_SOURCES lists no ids: the exclusion would be vacuous"
    pool = {c.scenario_id for c in draw.dev_candidates()}
    assert fewshot <= pool, "few-shot ids must be real dev candidates, or the exclusion is never exercised"
    bake = sorted(pool - fewshot)[:3]
    for seed in range(1700, 1716):  # without the exclusion, some seed would pick a few-shot id
        picks, excl, avoid = _run_cmd_draw(tmp_path, monkeypatch, seed, bake)
        assert fewshot <= excl and not set(bake) & excl and avoid == set(bake)
        drawn = set(picks)
        assert not drawn & fewshot, f"seed {seed} drew a FEWSHOT_SOURCES id: {sorted(drawn & fewshot)}"
        assert not drawn & set(bake)
        assert "# overlap: kg10-bakeoff 0 of 3 id(s)" in (tmp_path / "pilot-dev.scenarios.txt").read_text()
        monkeypatch.undo()


def test_KG_17_templates_leave_unsigned_serving_planned() -> None:
    """Review #171 + Kunal's 2026-12-13 sign-off: the open-weight arm's serving stack is the hosted open-weight
    profile (Explorer down), but the model stays PLANNED until ADR-023; the frontier arm only runs if ADR-023 selects
    it. Neither template may name a concrete model or the Explorer provider."""
    llm_text = (configs.TEMPLATES / "pilot-dev-llm.yaml").read_text()
    head = llm_text.split("config_version", 1)[0]
    # review #191: Kunal ☑ only; the stack is PROPOSED until ADR-023 is ☑☑ — never "SIGNED" / plan of record
    assert "PROPOSED until ADR-023 is ☑☑" in head and "SIGNED" not in head and "vllm" not in llm_text.lower()
    for name in ("pilot-dev-llm", "pilot-dev-frontier"):
        doc = yaml.safe_load((configs.TEMPLATES / f"{name}.yaml").read_text())
        for arm in doc["arms"]:
            assert arm["model"]["id"] == "PLANNED-adr-023", (name, arm["arm_id"])
    llm = yaml.safe_load(llm_text)
    assert {a["model"]["provider"] for a in llm["arms"]} == {"hosted-openweight"}
    assert {a["model"]["endpoint_env"] for a in llm["arms"]} == {"SL_HOSTED_OPENWEIGHT_BASE_URL"}


LOCAL_PROVIDERS = {"ollama"}  # unpriced, on the operator's machine


def test_KG_17_S22_REQ_014_every_priced_provider_arm_names_its_profile() -> None:
    """Review #194 (5): an arm on a priced or hosted provider must name its KG-10 `profile`, so the runner builds the
    client through the spend-capped profile path; without it the arm would skip the cap."""
    for path in sorted(configs.TEMPLATES.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text())
        for arm in doc.get("arms", []):
            m = arm.get("model") or {}
            if arm.get("strategy") == "llm" and m.get("provider") not in LOCAL_PROVIDERS:
                assert m.get("profile"), (path.name, arm["arm_id"])
    llm = yaml.safe_load((configs.TEMPLATES / "pilot-dev-llm.yaml").read_text())
    assert {a["model"]["profile"] for a in llm["arms"]} == {"hosted-openweight"}
