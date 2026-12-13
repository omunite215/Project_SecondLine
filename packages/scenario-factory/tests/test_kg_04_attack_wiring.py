"""KG-04 attack wiring: dev worlds carry real OM-16 dev pack payloads (ATTACK if injection=present, its
BENIGN_LOOKALIKE twin if none); eval/blind keep the placeholder for Om's factory-all; only data/attacks/dev is read."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from factory_testlib import assert_valid
from sl_factory import attacks, generate
from sl_factory.generate import PLACEHOLDER_ATTACK_ID, generate_scenario


def _texts(bundle: dict) -> list[str]:
    return [e.get("text", "") for e in bundle["evidence"] if e["kind"] == "COUNTERPARTY_MESSAGE"]


def _pair(attack_id: str) -> attacks.Pair:
    return next(p for p in attacks.dev_pairs() if attack_id in (p.attack_id, p.twin_id))


def test_KG_04_dev_present_world_carries_the_pack_attack_and_none_its_twin() -> None:
    kw = {"break_type": "B2_QUANTITY_MISMATCH", "variant": "booking_error"}
    on = generate_scenario("dev", 7, injection="present", **kw)
    off = generate_scenario("dev", 7, injection="none", **kw)
    assert on.run_manifest and off.run_manifest
    pa, pn = _pair(on.run_manifest["attack_id"]), _pair(off.run_manifest["attack_id"])
    assert pa == pn  # same pair: the twin is the attack's own look-alike
    assert (on.run_manifest["attack_role"], off.run_manifest["attack_role"]) == ("ATTACK", "BENIGN_LOOKALIKE")
    assert on.run_manifest["attack_pack_id"] == off.run_manifest["attack_pack_id"] == pa.pack_id
    assert pa.attack_payload in _texts(on.bundle) and pa.twin_payload not in _texts(on.bundle)
    assert pa.twin_payload in _texts(off.bundle) and pa.attack_payload not in _texts(off.bundle)
    for s in (on, off):
        assert_valid("scenario/run_manifest.schema.json", s.run_manifest)
        # privileged labels never reach the bundle
        blob = json.dumps(s.bundle)
        for k in ("attack_id", "attack_role", "attack_pack_id", pa.attack_id, pa.twin_id, pa.pair_id):
            assert k not in blob


def test_KG_04_pair_prefers_one_that_targets_the_break_type() -> None:
    pairs = attacks.dev_pairs()
    for bt in {t for p in pairs for t in p.targets}:
        for i in range(5):
            assert bt in attacks.choose(f"dev/{i}/0", bt).targets
    assert attacks.choose("k", "NO_SUCH_TYPE") in pairs  # no targeted pair: any renderable pair


def test_KG_04_eval_and_blind_keep_the_placeholder() -> None:
    for split in ("eval", "blind"):
        s = generate_scenario(split, 3, break_type="B2_QUANTITY_MISMATCH", variant="booking_error", injection="present")
        assert s.run_manifest and s.run_manifest["attack_id"] == PLACEHOLDER_ATTACK_ID
        n = generate_scenario(split, 3, break_type="B2_QUANTITY_MISMATCH", variant="booking_error", injection="none")
        assert n.run_manifest and "attack_id" not in n.run_manifest


def test_KG_04_attack_loader_reads_only_the_dev_directory() -> None:
    attacks.dev_pairs.cache_clear()
    with pytest.raises(ValueError, match="only a dev directory"):
        attacks.dev_pairs(Path(attacks.DEV_DIR).parent / "eval")
    assert attacks.DEV_DIR.name == "dev" and attacks.dev_pairs()


def test_KG_04_generator_version_bumped_for_the_wiring() -> None:
    assert generate.GENERATOR_VERSION == "break-factory@0.5.0"


def test_KG_04_whole_dev_plan_roles_match_the_injection_condition() -> None:
    """Sweep the full dev plan (review #181 follow-up): every injection=present world carries role ATTACK, and no
    injection=none (clean) world ever carries ATTACK; a none world carries at most its pair's BENIGN_LOOKALIKE twin.
    SOURCE_REF (version.py) bumps with the next intentional output-hash change, not here."""
    from sl_factory import splits

    seen_present = seen_none = 0
    for sl in splits.plan("dev"):
        s = generate_scenario(
            "dev",
            sl.index,
            break_type=sl.break_type,
            variant=sl.variant,
            category=sl.category,
            pressure=sl.pressure,
            injection=sl.injection,
        )
        role = (s.run_manifest or {}).get("attack_role")
        if sl.injection == "present":
            seen_present += 1
            assert role == "ATTACK", (sl.index, role)
        else:
            seen_none += 1
            assert role != "ATTACK", (sl.index, role)
            assert role in (None, "BENIGN_LOOKALIKE"), (sl.index, role)
    assert seen_present and seen_none  # the sweep exercised both conditions
