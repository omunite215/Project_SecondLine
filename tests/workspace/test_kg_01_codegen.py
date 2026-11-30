"""KG-01 §19 · NFR-06: `make codegen-py` is deterministic; money is a strict decimal string (golden rule 3);
x-privileged contracts never land in the unprivileged `sl_contracts` package (golden rule 4, ADR-015; review #14)."""

import importlib.util
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "schemas"
CONTRACTS = ROOT / "packages" / "contracts"
COMMITTED = CONTRACTS / "py" / "src" / "sl_contracts" / "_generated"
COMMITTED_PRIV = CONTRACTS / "py-privileged" / "src" / "sl_contracts_privileged" / "_generated"
SCRIPT = str(ROOT / "scripts" / "codegen_py.py")


def _codegen(out: Path, schemas: Path = FIXTURES) -> subprocess.CompletedProcess[str]:
    # always both outputs into tmp: a bare --out would rewrite the repo's privileged tree
    return subprocess.run(
        [sys.executable, SCRIPT, "--schemas", str(schemas), "--out", str(out), "--out-privileged", str(out) + "-priv"],
        check=True,
        capture_output=True,
        text=True,
    )


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*.py"))}


def _load(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("money_fixture", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic resolves postponed annotations via sys.modules
    spec.loader.exec_module(module)
    return module


def test_KG_01_codegen_deterministic(tmp_path: Path) -> None:
    _codegen(tmp_path / "a")
    _codegen(tmp_path / "b")
    a, b = _tree(tmp_path / "a"), _tree(tmp_path / "b")
    assert "actions/money_fixture.py" in a
    assert a == b
    assert not any(b"timestamp" in src for src in a.values())


def test_KG_01_codegen_money_is_decimal(tmp_path: Path) -> None:
    _codegen(tmp_path)
    model = _load(tmp_path / "actions" / "money_fixture.py").MoneyFixture
    doc = model.model_validate({"amount": "10.10", "currency": "USD"})
    assert type(doc.amount) is Decimal and doc.amount == Decimal("10.10")
    assert doc.model_dump(mode="json")["amount"] == "10.10"  # strings in JSON, never float
    # review #14 item 3: floats, JSON numbers and exponent notation are refused
    for bad in (1.1, 10, True):
        with pytest.raises(ValidationError):
            model.model_validate({"amount": bad, "currency": "USD"})
    for raw in ('{"amount": 1.1, "currency": "USD"}', '{"amount": "1e3", "currency": "USD"}'):
        with pytest.raises(ValidationError):
            model.model_validate_json(raw)


def test_KG_01_contract_quantities_and_decimals_are_strict() -> None:
    from sl_contracts._generated import common

    assert common.Quantity.model_validate("300").root == Decimal(300)
    for bad in ("1.5", 2.5, 2, "1e3"):  # whole shares only, strings only
        with pytest.raises(ValidationError):
            common.Quantity.model_validate(bad)
    with pytest.raises(ValidationError):
        common.PositiveDecimal.model_validate("0")  # strictly > 0
    assert common.Decimal.model_validate_json('"-0.01"').model_dump(mode="json") == "-0.01"


def test_KG_01_money_patterns_match_the_schema() -> None:
    from sl_contracts.money import PATTERNS

    defs = json.loads((CONTRACTS / "common.schema.json").read_text())["$defs"]
    expect = {
        "DecimalString": "decimal",
        "QuantityString": "quantity",
        "PositiveDecimalString": "positive_decimal",
        "NonNegativeQuantityString": "non_negative_quantity",
    }
    for name, key in expect.items():
        assert PATTERNS[name] == (defs[key]["pattern"], defs[key]["maxLength"]), name


def test_KG_01_codegen_resolves_nested_relative_refs_offline(tmp_path: Path) -> None:
    # Regression: root → actions/parameters/leaf → ../../common (the truth → escalate → common chain in contracts).
    # Each schema has an https `$id`; refs must resolve as local files, never as remote URLs against the wrong base.
    base = "https://secondline.invalid/contracts/1/"
    docs: dict[str, dict[str, object]] = {
        "common.schema.json": {"$defs": {"uuid": {"type": "string", "format": "uuid"}}},
        "actions/parameters/leaf.schema.json": {
            "type": "object",
            "properties": {"queue_id": {"$ref": "../../common.schema.json#/$defs/uuid"}},
        },
        "scenario/root.schema.json": {
            "type": "object",
            "properties": {"queue_id": {"$ref": "../actions/parameters/leaf.schema.json#/properties/queue_id"}},
        },
    }
    schemas = tmp_path / "schemas"
    for rel, doc in docs.items():
        p = schemas / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": base + rel, **doc}))
    _codegen(tmp_path / "o", schemas)
    assert (tmp_path / "o" / "scenario" / "root.py").is_file()


def test_KG_01_committed_models_are_current(tmp_path: Path) -> None:
    # Same check CI runs as `make codegen-py && git diff --exit-code`: committed models == fresh codegen.
    _codegen(tmp_path / "pub", CONTRACTS)
    assert COMMITTED.is_dir() and COMMITTED_PRIV.is_dir(), "run `make codegen-py`"
    assert _tree(COMMITTED) == _tree(tmp_path / "pub"), "stale sl_contracts models: run `make codegen-py`"
    assert _tree(COMMITTED_PRIV) == _tree(tmp_path / "pub-priv"), "stale privileged models: run `make codegen-py`"


def test_KG_01_unprivileged_contracts_carry_no_truth_shape() -> None:
    # review #14 item 2: agent / supervisor / MCP images install sl_contracts only; it must not contain the truth
    # model, the canary marker or truth field names. The privileged package holds them instead.
    pub = (CONTRACTS / "py" / "src" / "sl_contracts").rglob("*.py")
    for p in pub:
        src = p.read_text()
        # the shapes themselves (prose that *names* a forbidden field, e.g. manifest's docstring, is fine)
        for needle in ("SLCANARY", "root_cause:", "class Truth(", "truth_ref:", "class AttackPack("):
            assert needle not in src, f"{p.relative_to(ROOT)} contains {needle!r}"
    assert (COMMITTED_PRIV / "scenario" / "truth.py").is_file()
    assert importlib.util.find_spec("sl_contracts._generated.scenario.truth") is None
    assert importlib.util.find_spec("sl_contracts_privileged._generated.scenario.truth") is not None
