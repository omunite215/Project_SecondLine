"""SH-02 / KG-01 (golden rule 3): sl_contracts.money accepts only the schema's decimal strings, never floats.

Money, quantity, price and FX travel as JSON strings. These are the strict pydantic types the generated models use;
a lax `Decimal` would quietly accept 0.1 (a float), "1e3" or a fractional quantity that the Java side refuses.
"""

from decimal import Decimal

import pytest
from pydantic import TypeAdapter, ValidationError
from sl_contracts.money import DecimalString, NonNegativeQuantityString, PositiveDecimalString, QuantityString

DEC = TypeAdapter(DecimalString)
QTY = TypeAdapter(QuantityString)
POS = TypeAdapter(PositiveDecimalString)
NNQ = TypeAdapter(NonNegativeQuantityString)


def test_SH_02_decimal_string_round_trips_exactly():
    v = DEC.validate_python("3703.68")
    assert v == Decimal("3703.68")
    assert DEC.dump_python(v) == "3703.68"
    assert DEC.dump_json(DEC.validate_python("-0.010")) == b'"-0.010"'  # scale kept, never rounded


@pytest.mark.parametrize("bad", [0.1, 1, True, Decimal("1.5")])
def test_SH_02_non_strings_are_refused(bad):
    with pytest.raises(ValidationError, match="a decimal string is required"):
        DEC.validate_python(bad)


@pytest.mark.parametrize("bad", ["1e3", "01.5", "+1", "1.", ".5", " 1", "NaN", "Infinity", "1_000", ""])
def test_SH_02_non_schema_strings_are_refused(bad):
    with pytest.raises(ValidationError):
        DEC.validate_python(bad)


def test_SH_02_length_limit_is_enforced():
    DEC.validate_python("9" * 40)
    with pytest.raises(ValidationError):
        DEC.validate_python("9" * 41)


def test_SH_02_quantities_are_whole_numbers():
    assert QTY.validate_python("-300") == Decimal(-300)
    for bad in ("300.0", "0.5"):
        with pytest.raises(ValidationError):
            QTY.validate_python(bad)
    with pytest.raises(ValidationError):
        NNQ.validate_python("-1")
    assert NNQ.validate_python("0") == 0


def test_SH_02_positive_decimal_excludes_zero_and_negatives():
    assert POS.validate_python("0.0001") == Decimal("0.0001")
    for bad in ("0", "0.000", "-1"):
        with pytest.raises(ValidationError):
            POS.validate_python(bad)


def test_SH_02_json_schema_is_a_patterned_string():
    s = DEC.json_schema()
    assert s["type"] == "string" and s["format"] == "decimal" and s["maxLength"] == 40
