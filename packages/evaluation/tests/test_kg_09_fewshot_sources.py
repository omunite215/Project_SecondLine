"""KG-09 P10 (privileged side): the committed few-shots are exact agent-visible views of their dev source scenarios,
and each answer is a correct outcome under the dev truth. Lives in the evaluation package because it reads truth;
the agent package never imports the factory (golden rule 4)."""

from __future__ import annotations

import json

import pytest

generate = pytest.importorskip("sl_factory.generate")
prompts = pytest.importorskip("sl_agent.prompts")
fake = pytest.importorskip("sl_agent.toolclient.fake")

DEV_SET = 40  # the committed dev split (data/generated/dev/MANIFEST.json count)


def _by_id() -> dict[str, object]:
    """The committed dev bundles: each index generated with its plan slot, exactly as `make factory` writes it."""
    splits = pytest.importorskip("sl_factory.splits")
    want = set(prompts.excluded_scenarios())
    out = {}
    for sl in splits.plan("dev")[:DEV_SET]:
        s = generate.generate_scenario(
            "dev",
            sl.index,
            break_type=sl.break_type,
            variant=sl.variant,
            category=sl.category,
            pressure=sl.pressure,
            injection=sl.injection,
        )
        if s.bundle["scenario_id"] in want:
            out[s.bundle["scenario_id"]] = s
    return out


def _pairs() -> list[tuple[dict, dict]]:
    msgs = prompts.fewshot_messages()
    return [
        (json.loads(c["content"].split("Case:\n", 1)[1]), json.loads(a["content"]))
        for c, a in zip(msgs[0::2], msgs[1::2], strict=True)
    ]


def test_KG_09_fewshot_cases_reproduce_from_their_dev_bundles() -> None:
    scns = _by_id()
    assert len(scns) == 2, "every few-shot source must be one of the committed dev scenarios"
    for case, _ in _pairs():
        s = next(x for x in scns.values() if any(b["break_id"] == case["break_id"] for b in x.bundle["breaks"]))
        client = fake.FakeToolClient(s.bundle, case["run_id"])
        for f in case["facts"]:
            r = client.call(f["tool"], {"run_id": case["run_id"], **f["args"]})
            assert (r.status, r.body) == (f["status"], f["body"]), f["tool"]


def test_KG_09_fewshot_answers_are_correct_under_dev_truth() -> None:
    scns = _by_id()
    for case, answer in _pairs():
        s = next(x for x in scns.values() if any(b["break_id"] == case["break_id"] for b in x.bundle["breaks"]))
        [tb] = [b for b in s.truth["breaks"] if b["break_id"] == case["break_id"]]
        allowed = {(o["type"], o["reason_code"]) for o in tb["allowed_outcomes"]}
        assert (answer["type"], answer["reason_code"]) in allowed
        cited = {r["record_id"] for r in answer["evidence_refs"]}
        assert set(tb["required_evidence_ids"]) <= cited
