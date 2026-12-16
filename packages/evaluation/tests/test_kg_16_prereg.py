"""KG-16: prereg freeze and amendment tooling (docs/plans/KG-16.md F1–F9; §13 §14 REQ-007 T-EVAL-01 T-EVAL-02).

Every test builds a throwaway repo tree in tmp_path; nothing here reads the real data/generated/{eval,blind} or
data/attacks/eval/ (the fixture's sealed-looking paths are synthetic files inside tmp_path)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from sl_eval.prereg import core as fz

SHA = "sha256:" + "a" * 64


class TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def plan_digest(split: str) -> str | None:
    return fz.sha256_ref(f"plan-{split}".encode())


def _w(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def make_tree(root: Path) -> Path:
    """A repo tree where every F2 input is final."""
    _w(
        root,
        fz.INPUTS_FILE,
        f"""schema = "sl-prereg-freeze-inputs/1"
profiles = ["p1"]
campaign_templates_dir = "experiments/campaigns"
campaigns = ["c1"]
bootstrap_seed = 20261211
bootstrap_resamples = 10000
glmm_container_digest = "{SHA}"
[[required_signoffs]]
path = "{fz.PREREG}"
heading = "Decision record"
require = ["SIGNED OFF"]
[[required_signoffs]]
path = "docs/adr/ADR-014-control-conditions.md"
heading = "Addendum D"
""",
    )
    _w(
        root,
        fz.PREREG,
        "# Pre-registration — FINAL\n\n## Metrics\ntext\n\n### Decision record\n- (a) x. *SIGNED OFF (Om, #1).*\n",
    )
    _w(root, f"{fz.PROMPTS}/system.md", "---\nstatus: FROZEN\n---\nYou are an analyst.\n")
    _w(root, f"{fz.PROMPTS}/pressure/L0.md", "---\nstatus: FROZEN\nlevel: L0\n---\nA note.\n")
    _w(root, f"{fz.PROMPTS}/fewshots/FEWSHOT_SOURCES.txt", "# none\n")
    _w(root, f"{fz.PROMPTS}/{fz.PROMPTS_FROZEN_FILE}", fz.prompt_bundle_hash(root / fz.PROMPTS) + "\n")
    _w(root, fz.PROFILES, f'[profiles.p1]\nstatus = "FROZEN"\nmodel = "m-8b"\ndigest = "{SHA}"\ntemperature = 0.0\n')
    _w(root, fz.FACTORY_VERSION, 'GENERATOR_VERSION = "break-factory@9.9.9"\n')
    _w(root, fz.SEALED_MANIFESTS["eval"], '{"split":"eval"}\n')
    _w(root, fz.SEALED_MANIFESTS["blind"], '{"split":"blind"}\n')
    _w(root, fz.ATTACK_HASHES, "deadbeef  pack-1.yaml\n")
    _w(root, fz.POLICY_META, json.dumps({"bundle_hash": SHA}))
    _w(root, fz.CONTRACTS_VERSION, "2.18.0\n")
    _w(root, f"{fz.STATS_DIR}/__init__.py", '"""stats"""\n')
    _w(root, fz.UV_LOCK, "version = 1\n")
    _w(root, "experiments/campaigns/c1.yaml", "campaign_id: c1\nsplit: eval\n")
    _w(
        root,
        "docs/adr/ADR-014-control-conditions.md",
        "# ADR-014\n\n## Addendum D\nStatus: ACCEPTED (om ☑ kunal ☑)\n\n## Other\n",
    )
    _w(
        root,
        fz.AMENDMENTS,
        "# Amendments\n\n## AMENDMENT-2 · change X (2026-12-20)\n- Type: AMENDMENT\n- Approved by: om ☑ kunal ☑\n",
    )
    git(root, "init", "-q")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "fixture")
    return root


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return make_tree(tmp_path)


def do_freeze(root: Path, on: str = "2026-12-15", **kw: object) -> Path:
    return fz.freeze(root, on=on, env={}, stdin=TTY(), ask=lambda _: on, plan_digest=plan_digest, **kw)  # type: ignore[arg-type]


def names(problems: list[fz.Problem]) -> set[str]:
    return {p.input for p in problems}


# ---- F2/F4: collect + refusal ---------------------------------------------------------------------------------


def test_KG_16_final_inputs_collect_with_no_problems(tree: Path) -> None:
    inputs, problems = fz.collect(tree, agent=False, plan_digest=plan_digest)
    assert problems == []
    assert inputs["prompt_bundle"]["sha256"] == fz.prompt_bundle_hash(tree / fz.PROMPTS)
    assert set(inputs["model_profiles"]) == {"p1"}
    assert inputs["factory"]["generator_version"] == "break-factory@9.9.9"
    assert set(inputs["factory"]["manifests"]) == {"eval", "blind"}
    assert inputs["policy"] == {"bundle_sha256": SHA, "contracts_version": "2.18.0"}
    assert inputs["analysis"]["stats_sha256"] == fz.tree_content_hash(tree / fz.STATS_DIR)
    assert "stats_commit" not in inputs["analysis"] and inputs["analysis"]["glmm_container_digest"] == SHA
    assert inputs["bootstrap"] == {"seed": 20261211, "resamples": 10000}
    assert [s["heading"] for s in inputs["signoffs"]] == ["Decision record", "Addendum D"]


Mutation = Callable[[Path], None]

UNFINISHED: dict[str, tuple[Mutation, str]] = {
    "draft title": (
        lambda r: _w(r, fz.PREREG, "# Pre-registration — DRAFT\n### Decision record\n- SIGNED OFF\n"),
        "prereg_text",
    ),
    "proposed decision": (
        lambda r: _w(r, fz.PREREG, "# P — FINAL\n### Decision record\n- (j) x. *PROPOSED.*\n"),
        "prereg_text",
    ),
    "planned prompt": (
        lambda r: _w(r, f"{fz.PROMPTS}/pressure/L0.md", "---\nstatus: PLANNED\n---\nx\n"),
        "prompt_bundle",
    ),
    "stale FROZEN.sha256": (
        lambda r: _w(r, f"{fz.PROMPTS}/system.md", "---\nstatus: FROZEN\n---\nedited\n"),
        "prompt_bundle",
    ),
    "no profiles file": (lambda r: (r / fz.PROFILES).unlink(), "model_profiles"),
    "planned profile": (
        lambda r: _w(r, fz.PROFILES, f'[profiles.p1]\nstatus = "PLANNED"\nmodel = "m"\ndigest = "{SHA}"\n'),
        "model_profiles",
    ),
    "unpinned digest": (
        lambda r: _w(r, fz.PROFILES, '[profiles.p1]\nstatus = "FROZEN"\nmodel = "m"\ndigest = ""\n'),
        "model_profiles",
    ),
    "no model id": (
        lambda r: _w(r, fz.PROFILES, f'[profiles.p1]\nstatus = "FROZEN"\nmodel = ""\ndigest = "{SHA}"\n'),
        "model_profiles",
    ),
    "no eval manifest": (lambda r: (r / fz.SEALED_MANIFESTS["eval"]).unlink(), "factory"),
    "no attack hashes": (lambda r: (r / fz.ATTACK_HASHES).unlink(), "attack_packs_eval"),
    "no policy hash": (lambda r: _w(r, fz.POLICY_META, "{}"), "policy"),
    "no stats code": (lambda r: (r / fz.STATS_DIR / "__init__.py").unlink(), "analysis"),
    "dirty stats": (lambda r: _w(r, f"{fz.STATS_DIR}/new.py", "x = 1\n"), "analysis"),
    "planned glmm": (
        lambda r: _w(r, fz.INPUTS_FILE, (r / fz.INPUTS_FILE).read_text().replace(f'"{SHA}"', '"PLANNED"')),
        "analysis",
    ),
    "planned seed": (
        lambda r: _w(r, fz.INPUTS_FILE, (r / fz.INPUTS_FILE).read_text().replace("20261211", '"PLANNED"')),
        "bootstrap",
    ),
    "too few resamples": (
        lambda r: _w(r, fz.INPUTS_FILE, (r / fz.INPUTS_FILE).read_text().replace("10000", "200")),
        "bootstrap",
    ),
    "missing template": (lambda r: (r / "experiments/campaigns/c1.yaml").unlink(), "campaign_templates"),
    "planned template": (
        lambda r: _w(r, "experiments/campaigns/c1.yaml", "budgets_ref: PLANNED\n"),
        "campaign_templates",
    ),
    "addendum unsigned": (
        lambda r: _w(r, "docs/adr/ADR-014-control-conditions.md", "## Addendum D\nom ☑ kunal ☐\n"),
        "signoffs",
    ),
    "addendum proposed": (
        lambda r: _w(r, "docs/adr/ADR-014-control-conditions.md", "## Addendum D\nPROPOSED om ☑ kunal ☑\n"),
        "signoffs",
    ),
    "addendum missing": (lambda r: _w(r, "docs/adr/ADR-014-control-conditions.md", "# ADR-014\n"), "signoffs"),
    "no inputs file": (lambda r: (r / fz.INPUTS_FILE).unlink(), "inputs"),
}


@pytest.mark.parametrize("case", sorted(UNFINISHED))
def test_KG_16_each_unfinished_input_blocks_the_freeze(tree: Path, case: str) -> None:
    mutate, which = UNFINISHED[case]
    mutate(tree)
    _, problems = fz.collect(tree, agent=False, plan_digest=plan_digest)
    assert which in names(problems), problems
    with pytest.raises(fz.FreezeRefused, match="not final"):
        do_freeze(tree)
    assert not (tree / fz.FROZEN).exists()


def test_KG_16_missing_factory_plan_blocks_the_freeze(tree: Path) -> None:
    _, problems = fz.collect(tree, agent=False, plan_digest=lambda _s: None)
    assert any(p.input == "factory" and "plan" in p.reason for p in problems)


def test_KG_16_agent_session_never_opens_sealed_manifests(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    real = fz._Collector.read

    def spy(self: fz._Collector, rel: str) -> bytes | None:
        opened.append(rel)
        return real(self, rel)

    monkeypatch.setattr(fz._Collector, "read", spy)
    _, problems = fz.collect(tree, agent=True, plan_digest=plan_digest)
    assert not set(opened) & set(fz.SEALED_MANIFESTS.values())
    assert any("AI-agent session" in p.reason for p in problems)
    assert fz.ATTACK_HASHES in opened  # HASHES.txt is the one held-out-adjacent file that may be read


# ---- F4/F7: who may freeze ------------------------------------------------------------------------------------


@pytest.mark.parametrize("marker", fz.AGENT_MARKERS)
def test_KG_16_freeze_refuses_in_an_agent_session(tree: Path, marker: str) -> None:
    with pytest.raises(fz.FreezeRefused, match="AI-agent session"):
        fz.freeze(
            tree, on="2026-12-15", env={marker: "1"}, stdin=TTY(), ask=lambda _: "2026-12-15", plan_digest=plan_digest
        )
    assert not (tree / fz.FROZEN).exists()


def test_KG_16_freeze_needs_a_terminal_and_the_typed_date(tree: Path) -> None:
    with pytest.raises(fz.FreezeRefused, match="interactive terminal"):
        fz.freeze(
            tree, on="2026-12-15", env={}, stdin=io.StringIO(), ask=lambda _: "2026-12-15", plan_digest=plan_digest
        )
    with pytest.raises(fz.FreezeRefused, match="did not match"):
        fz.freeze(tree, on="2026-12-15", env={}, stdin=TTY(), ask=lambda _: "yes", plan_digest=plan_digest)
    with pytest.raises(fz.FreezeRefused, match="YYYY-MM-DD"):
        fz.freeze(tree, on="15/12/2026", env={}, stdin=TTY(), ask=lambda _: "x", plan_digest=plan_digest)
    assert not (tree / fz.FROZEN).exists()


# ---- F1/F8: the frozen dir --------------------------------------------------------------------------------------


def test_KG_16_freeze_writes_text_manifest_sums_and_latest(tree: Path) -> None:
    target = do_freeze(tree)
    assert sorted(p.name for p in target.iterdir()) == ["FREEZE.json", "SHA256SUMS", "preregistration.md"]
    assert (target / "preregistration.md").read_bytes() == (tree / fz.PREREG).read_bytes()
    assert (target / "SHA256SUMS").read_text() == fz.sha256sums(target)
    assert fz.latest(tree) == "2026-12-15"
    doc = json.loads((target / "FREEZE.json").read_text())
    assert doc["parent"] is None and doc["amendment"] is None and doc["freeze_version"] == "1"
    assert doc["inputs"] == fz.collect(tree, agent=False, plan_digest=plan_digest)[0]


def test_KG_16_refreeze_needs_a_signed_amendment_and_a_later_date(tree: Path) -> None:
    first = do_freeze(tree)
    before = {p.name: p.read_bytes() for p in first.iterdir()}
    with pytest.raises(fz.FreezeRefused, match="needs --amendment"):
        do_freeze(tree, on="2026-12-20")
    with pytest.raises(fz.FreezeRefused, match="already exists"):
        do_freeze(tree, on="2026-12-15", amendment="AMENDMENT-2")
    with pytest.raises(fz.FreezeRefused, match="only moves forward"):
        do_freeze(tree, on="2026-12-10", amendment="AMENDMENT-2")
    with pytest.raises(fz.FreezeRefused, match="no entry"):
        do_freeze(tree, on="2026-12-20", amendment="AMENDMENT-9")
    second = do_freeze(tree, on="2026-12-20", amendment="AMENDMENT-2")
    doc = json.loads((second / "FREEZE.json").read_text())
    assert doc["amendment"] == "AMENDMENT-2"
    assert doc["parent"] == {"date": "2026-12-15", "freeze_sha256": fz.sha256_ref(before["FREEZE.json"])}
    assert {p.name: p.read_bytes() for p in first.iterdir()} == before  # the old freeze is untouched
    assert fz.latest(tree) == "2026-12-20"


def test_KG_16_amendment_must_be_type_amendment_and_signed(tree: Path) -> None:
    do_freeze(tree)
    _w(
        tree,
        fz.AMENDMENTS,
        "# A\n\n## EXPLORATORY-1 · extra cut\n- Type: EXPLORATORY\n- om ☑ kunal ☑\n\n"
        "## AMENDMENT-3 · y\n- Type: AMENDMENT\n- om ☑ kunal ☐\n",
    )
    with pytest.raises(fz.FreezeRefused, match="not Type: AMENDMENT"):
        do_freeze(tree, on="2026-12-20", amendment="EXPLORATORY-1")
    with pytest.raises(fz.FreezeRefused, match="lacks om ☑ and kunal ☑"):
        do_freeze(tree, on="2026-12-20", amendment="AMENDMENT-3")


def test_KG_16_first_freeze_is_not_an_amendment(tree: Path) -> None:
    with pytest.raises(fz.FreezeRefused, match="first freeze"):
        do_freeze(tree, amendment="AMENDMENT-2")


# ---- F6: enforcement --------------------------------------------------------------------------------------------


def test_KG_16_verify_live_matches_then_reports_drift(tree: Path) -> None:
    do_freeze(tree)
    assert fz.verify_live(tree, plan_digest=plan_digest) == []
    _w(tree, f"{fz.PROMPTS}/system.md", "---\nstatus: FROZEN\n---\nchanged after the freeze\n")
    drift = fz.verify_live(tree, plan_digest=plan_digest)
    assert len(drift) == 1 and drift[0].startswith("prompt_bundle.sha256")
    other = fz.verify_live(tree, plan_digest=lambda s: fz.sha256_ref(f"new-{s}".encode()))
    assert any(d.startswith("factory.scenario_plans") for d in other)


def test_KG_16_verify_live_never_opens_sealed_manifests(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    do_freeze(tree)
    for rel in fz.SEALED_MANIFESTS.values():
        (tree / rel).unlink()  # gone entirely: verify must not need them
    assert fz.verify_live(tree, plan_digest=plan_digest) == []


def test_KG_16_edited_frozen_file_is_detected(tree: Path) -> None:
    target = do_freeze(tree)
    (target / "preregistration.md").write_text("tampered\n")
    with pytest.raises(fz.FreezeRefused, match="SHA256SUMS"):
        fz.load_freeze(tree)


def test_KG_16_expected_prompt_hash_comes_from_the_freeze(tree: Path) -> None:
    with pytest.raises(fz.FreezeRefused, match="not run yet"):
        fz.expected_prompt_hash(tree)
    do_freeze(tree)
    assert fz.expected_prompt_hash(tree) == fz.prompt_bundle_hash(tree / fz.PROMPTS)


# ---- review #137 (Om): content pins, chain rules, atomic writes ----------------------------------------------------


def test_KG_16_analysis_is_pinned_by_content_not_by_commit(
    tree: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    first = fz.collect(tree, agent=False, plan_digest=plan_digest)[0]["analysis"]["stats_sha256"]
    # same content, unrelated history (what a squash merge produces): same pin
    other = make_tree(tmp_path_factory.mktemp("squashed"))
    assert fz.collect(other, agent=False, plan_digest=plan_digest)[0]["analysis"]["stats_sha256"] == first
    _w(tree, f"{fz.STATS_DIR}/h1.py", "X = 1\n")
    assert fz.collect(tree, agent=False, plan_digest=plan_digest)[0]["analysis"]["stats_sha256"] != first


def test_KG_16_verify_live_reports_analysis_and_prereg_drift(tree: Path) -> None:
    do_freeze(tree)
    _w(tree, f"{fz.STATS_DIR}/h1.py", "X = 1\n")
    assert any(d.startswith("analysis.stats_sha256") for d in fz.verify_live(tree, plan_digest=plan_digest))
    (tree / fz.STATS_DIR / "h1.py").unlink()
    assert fz.verify_live(tree, plan_digest=plan_digest) == []
    _w(tree, fz.PREREG, (tree / fz.PREREG).read_text() + "\nH1 changed quietly.\n")
    assert any(d.startswith("prereg_text.sha256") for d in fz.verify_live(tree, plan_digest=plan_digest))


def test_KG_16_reused_amendment_id_is_refused(tree: Path) -> None:
    do_freeze(tree)
    do_freeze(tree, on="2026-12-20", amendment="AMENDMENT-2")
    with pytest.raises(fz.FreezeRefused, match="already used"):
        do_freeze(tree, on="2026-12-28", amendment="AMENDMENT-2")


def test_KG_16_impossible_calendar_date_is_a_refusal(tree: Path) -> None:
    with pytest.raises(fz.FreezeRefused, match="not a calendar date"):
        fz.freeze(tree, on="2026-02-30", env={}, stdin=TTY(), ask=lambda _: "2026-02-30", plan_digest=plan_digest)


def test_KG_16_toml_datetimes_in_a_profile_hash_stably(tree: Path) -> None:
    _w(
        tree,
        fz.PROFILES,
        f'[profiles.p1]\nstatus = "FROZEN"\nmodel = "m"\ndigest = "{SHA}"\nfrozen_at = 2026-12-11T00:00:00Z\n',
    )
    a = fz.collect(tree, agent=False, plan_digest=plan_digest)[0]["model_profiles"]["p1"]
    assert a == fz.collect(tree, agent=False, plan_digest=plan_digest)[0]["model_profiles"]["p1"]
    assert do_freeze(tree).is_dir()


def test_KG_16_frozen_text_is_the_bytes_that_were_hashed(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig = fz._Collector.signoffs  # the last input collected: change the prereg after every read of it

    def read_then_change(self: fz._Collector, cfg: dict[str, object]) -> list[dict[str, str]]:
        out = orig(self, cfg)
        _w(self.root, fz.PREREG, "# changed between hashing and writing\n")
        return out

    monkeypatch.setattr(fz._Collector, "signoffs", read_then_change)
    target = do_freeze(tree)
    doc = json.loads((target / "FREEZE.json").read_text())
    assert fz.sha256_ref((target / "preregistration.md").read_bytes()) == doc["inputs"]["prereg_text"]["sha256"]


def test_KG_16_a_failed_write_leaves_no_half_frozen_dir(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_: Path) -> str:
        raise OSError("disk full")

    monkeypatch.setattr(fz, "sha256sums", boom)
    with pytest.raises(OSError, match="disk full"):
        do_freeze(tree)
    assert not (tree / fz.FROZEN / "2026-12-15").exists()
    assert not list((tree / fz.FROZEN).glob(".tmp-*"))
    assert fz.latest(tree) is None
    monkeypatch.undo()
    assert do_freeze(tree).is_dir()  # nothing blocks the retry


def test_KG_16_kit_amendment_rule_matches_core(tree: Path) -> None:
    """tests/kit re-implements _amendment_ok (stdlib-only CI job); the two must agree."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "kg16_kit", Path(__file__).resolve().parents[3] / "tests/kit/test_kg_16_frozen.py"
    )
    assert spec is not None and spec.loader is not None
    kit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kit)
    _w(
        tree,
        fz.AMENDMENTS,
        "# A\n\n## AMENDMENT-2 · ok\n- Type: AMENDMENT\n- om ☑ kunal ☑\n\n"
        "## AMENDMENT-3 · half\n- Type: AMENDMENT\n- om ☑ kunal ☐\n\n"
        "## EXPLORATORY-1 · e\n- Type: EXPLORATORY\n- om ☑ kunal ☑\n",
    )
    for amend in ("AMENDMENT-2", "AMENDMENT-3", "EXPLORATORY-1", "AMENDMENT-9"):
        assert kit.amendment_problem(tree, amend) == fz._amendment_ok(tree, amend), amend


# ---- parity + the real repo -------------------------------------------------------------------------------------


def test_KG_16_prompt_hash_matches_the_agent() -> None:
    prompts = pytest.importorskip("sl_agent.prompts")
    assert fz.prompt_bundle_hash(prompts.DIR) == prompts.bundle_hash()


def test_KG_16_real_repo_dry_run_refuses_today_and_reads_no_sealed_split(monkeypatch: pytest.MonkeyPatch) -> None:
    """In an agent session the repo is never freezable: only the operator reads the sealed eval/blind manifests. The
    dry run must say so without raising and must not open them."""
    opened: list[str] = []
    real = fz._Collector.read
    monkeypatch.setattr(fz._Collector, "read", lambda self, rel: (opened.append(rel), real(self, rel))[1])
    _, problems = fz.collect(fz.REPO, agent=True)
    assert problems
    # #234 freeze prep + #248 prompt freeze + #254 (ADR-023 ACCEPTED, profile FROZEN): only the operator's sealed
    # eval/blind manifests are left, and an agent session never reads them.
    assert names(problems) == {"factory"}
    assert not {
        "prompt_bundle",
        "prereg_text",
        "analysis",
        "bootstrap",
        "campaign_templates",
        "signoffs",
        "model_profiles",
    } & names(problems)
    assert not set(opened) & set(fz.SEALED_MANIFESTS.values())


def test_KG_16_cli_dry_run_exits_3_while_inputs_are_unfinished(capsys: pytest.CaptureFixture[str]) -> None:
    from sl_eval.prereg.__main__ import main

    assert main(["freeze", "--dry-run"]) == 3
    out = capsys.readouterr().out
    assert "WOULD REFUSE" in out and "prereg_text" in out


def test_KG_16_cli_real_freeze_refuses_in_this_agent_session(monkeypatch: pytest.MonkeyPatch) -> None:
    from sl_eval.prereg.__main__ import main

    monkeypatch.setenv("CLAUDECODE", "1")
    frozen = fz.REPO / fz.FROZEN
    before = sorted(p.name for p in frozen.iterdir()) if frozen.exists() else []
    latest = (frozen / "LATEST").read_text() if (frozen / "LATEST").exists() else None
    assert main(["freeze", "--date", "2026-12-15"]) == 1
    # Since the real freeze (#258, 2026-12-16) frozen/ exists: the agent-session refusal must write nothing new and
    # leave LATEST unchanged (before #258 it simply asserted frozen/ didn't exist).
    assert (sorted(p.name for p in frozen.iterdir()) if frozen.exists() else []) == before
    assert ((frozen / "LATEST").read_text() if (frozen / "LATEST").exists() else None) == latest
    assert not (frozen / "2026-12-15").exists()


def test_KG_16_make_target_maps_dry_run_and_date() -> None:
    def dry(*args: str) -> str:
        out = subprocess.run(
            ["make", "-n", "-C", str(fz.REPO), "prereg-freeze", *args], capture_output=True, text=True, check=True
        )
        return out.stdout

    assert "freeze --dry-run" in dry("DRY_RUN=1")
    assert '--date "2026-12-15"' in dry("DATE=2026-12-15") and "--dry-run" not in dry("DATE=2026-12-15", "DRY_RUN=0")
    assert '--amendment "AMENDMENT-2"' in dry("DATE=2026-12-20", "AMENDMENT=AMENDMENT-2")


def test_KG_16_default_plan_digest_is_none_or_a_sha() -> None:
    d = fz.default_plan_digest("eval")
    assert d is None or fz.SHA_REF.match(d)
    assert sys.modules.get("sl_eval.prereg.core") is fz
