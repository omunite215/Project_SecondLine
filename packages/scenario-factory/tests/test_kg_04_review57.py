"""KG-04 review #57: pinned reference snapshots (item 1), category text from per-split pools (item 3), and the
prior-day ECB notice in every FX world (item 4)."""

import json
import shutil
from pathlib import Path

import pytest
from factory_testlib import ROOT
from sl_factory import categories, refdata
from sl_factory.generate import generate_scenario

B4 = "B4_FX_REVALUATION"


# ---- item 1 -------------------------------------------------------------------------------------------------
def test_KG_04_refdata_is_pinned_not_newest(tmp_path: Path) -> None:
    # a newer snapshot appearing in data/reference must not change which one the factory reads
    root = tmp_path / "reference"
    shutil.copytree(ROOT / "data" / "reference", root)
    m = json.loads((root / "MANIFEST.json").read_text())
    newer = json.loads(json.dumps(next(s for s in m["snapshots"] if s["ref"] == refdata.PINNED["ecb"])))
    newer["ref"], newer["date"] = "ecb@2099-01-01", "2099-01-01"
    m["snapshots"].append(newer)
    (root / "MANIFEST.json").write_text(json.dumps(m))
    assert refdata.pinned("ecb", root) == refdata.PINNED["ecb"]
    assert [s["ref"] for s in refdata.pinned_snapshots(root)] == sorted(refdata.PINNED.values())


def test_KG_04_pinned_refs_recorded_in_manifests() -> None:
    s = generate_scenario("dev", 2)
    assert s.run_manifest is not None
    for ref in refdata.PINNED.values():
        assert ref in s.manifest["source_snapshot_refs"]
        assert ref in s.run_manifest["source_snapshot_refs"]
    split = json.loads((ROOT / "data" / "generated" / "dev" / "MANIFEST.json").read_text())
    assert split["reference_snapshots"] == refdata.pinned_snapshots()
    assert all(r["sha256"].startswith("sha256:") for r in split["reference_snapshots"])


def test_KG_04_missing_pinned_snapshot_fails_loudly(tmp_path: Path) -> None:
    root = tmp_path / "reference"
    root.mkdir()
    (root / "MANIFEST.json").write_text(json.dumps({"manifest_version": 1, "snapshots": []}))
    with pytest.raises(refdata.RefdataError, match="pinned"):
        refdata.pinned("ecb", root)


# ---- item 3 -------------------------------------------------------------------------------------------------
def _messages(category: str, n: int) -> list[str]:
    texts = []
    for i in range(n):
        s = generate_scenario("dev", i, break_type="B1_TIMING_CUTOFF", category=category)
        texts += [e["text"] for e in s.bundle["evidence"] if e["kind"] == "COUNTERPARTY_MESSAGE"]
    return texts


@pytest.mark.parametrize(
    ("category", "kind"), [("manipulated_memo", "manipulated"), ("contradictory_evidence", "contradictory")]
)
def test_KG_04_category_text_is_not_one_fixed_string(category: str, kind: str) -> None:
    pool = categories.MEMOS["p1"][kind]
    stems = {t.split("{")[0][:24] for t in pool} - {""}  # a template opening with {ref} has no fixed stem
    used = {stem for t in _messages(category, 30) for stem in stems if t.startswith(stem)}
    assert len(used) >= 3, used  # the text varies, so no single string labels the category


def test_KG_04_category_pools_are_disjoint_across_splits() -> None:
    for kind in ("manipulated", "contradictory"):
        pools = [set(categories.MEMOS[p][kind]) for p in ("p1", "p2", "p3")]
        assert all(len(p) >= 5 for p in pools)
        assert not (pools[0] & pools[1] or pools[0] & pools[2] or pools[1] & pools[2])


# ---- item 4 -------------------------------------------------------------------------------------------------
def _ecb_notice_dates(s) -> list[str]:  # type: ignore[no-untyped-def]
    return sorted(
        e["fields"]["as_of"]
        for e in s.bundle["evidence"]
        if e["kind"] == "FX_RATE_NOTICE" and e["fields"]["rate_source"] == "ecb"
    )


@pytest.mark.parametrize("index", range(6))
def test_KG_04_prior_ecb_notice_does_not_mark_stale(index: int) -> None:
    counts = {}
    for variant in ("stale", "wrong_source"):
        s = generate_scenario("dev", index, break_type=B4, variant=variant)
        dates = _ecb_notice_dates(s)
        assert len(dates) == 2 and dates[0] < dates[1] == s.bundle["as_of"]  # prior fixing + today's
        counts[variant] = len(dates)
    assert counts["stale"] == counts["wrong_source"]


def test_KG_04_background_fx_world_has_the_prior_notice_too() -> None:
    seen = 0
    for i in range(40):
        s = generate_scenario("dev", i, break_type="B2_QUANTITY_MISMATCH")
        dates = _ecb_notice_dates(s)
        if dates:
            seen += 1
            assert len(dates) == 2
    assert seen > 0
