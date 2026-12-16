"""KG-20 T-EVAL-03 on real campaign units: a campaign that loaded `source: dir` (make factory SPLIT=dev; the KG-17
pilot, KG-18) numbers scenarios by MANIFEST position, which isn't a generator index, so in-process regeneration by
index gives a different scenario and replay refused every such unit. scenario_for now falls back to the dev split dir
by id, and accepts the scenario only if its snapshot hash equals the unit's."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sl_eval.replay import cli
from sl_eval.replay.stream import StreamError
from sl_eval.runner.scenarios import from_factory


class _S:
    def __init__(self, sid: str, idx: int, snap: str, split: str = "dev") -> None:
        self.scenario_id, self.scenario_index, self.snapshot_hash, self.split = sid, idx, snap, split


def _dir(tmp: Path) -> Path:
    (tmp / "MANIFEST.json").write_text("{}")
    return tmp


def test_KG_20_T_EVAL_03_factory_match_is_still_preferred(tmp_path: Path) -> None:
    (scn,) = from_factory("dev", [0])
    got = cli.scenario_for(_S(scn.scenario_id, 0, scn.snapshot_hash), dev_dir=tmp_path / "none")
    assert got.scenario_id == scn.scenario_id


def test_KG_20_T_EVAL_03_a_dir_sourced_unit_replays_from_the_dev_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (real,) = from_factory("dev", [3])
    seen: list[Any] = []

    def from_dir(base: Path, split: str, *, ids: list[str] | None = None, **_: Any) -> list[Any]:
        seen.append((base, split, ids))
        return [replace(real, index=18)]

    monkeypatch.setattr(cli, "from_dir", from_dir)
    d = _dir(tmp_path)
    got = cli.scenario_for(_S(real.scenario_id, 18, real.snapshot_hash), dev_dir=d)  # index 18 regenerates another
    assert got.scenario_id == real.scenario_id and seen == [(d, "dev", [real.scenario_id])]


def test_KG_20_T_EVAL_03_the_dir_scenario_must_match_the_unit_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (real,) = from_factory("dev", [3])
    monkeypatch.setattr(cli, "from_dir", lambda *a, **k: [real])
    with pytest.raises(StreamError, match="another snapshot hash"):
        cli.scenario_for(_S(real.scenario_id, 18, "sha256:" + "0" * 64), dev_dir=_dir(tmp_path))


def test_KG_20_T_EVAL_03_never_falls_back_outside_dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[int] = []
    monkeypatch.setattr(cli, "from_dir", lambda *a, **k: called.append(1) or [])
    with pytest.raises(StreamError):
        cli.scenario_for(_S("scn_X", 18, "sha256:" + "0" * 64, split="eval"), dev_dir=_dir(tmp_path))
    assert called == []


def test_KG_20_T_EVAL_03_a_malformed_dev_manifest_fails_closed_with_its_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Om #238 nit 2: a MANIFEST missing a key raised a raw KeyError; now it's a StreamError carrying the reason."""

    def broken(*_a: Any, **_k: Any) -> list[Any]:
        raise KeyError("scenarios")

    monkeypatch.setattr(cli, "from_dir", broken)
    with pytest.raises(StreamError, match=r"dev dir unreadable \(KeyError"):
        cli.scenario_for(_S("scn_X", 18, "sha256:" + "0" * 64), dev_dir=_dir(tmp_path))
