"""Strict decimal-string types for the generated models (KG-01 review #14 item 3; golden rule 3).

The contracts encode money, quantities, prices and FX as JSON *strings* with a pattern and a length limit
(common.schema.json `decimal`, `quantity`, `positive_decimal`, `non_negative_quantity`). A bare `Decimal`
field would let pydantic's lax mode accept floats, exponent notation and fractional quantities that the schema
and the Java side reject. These types accept only a string that matches the schema, hold a `Decimal`, and
serialize back to the same plain string. `codegen_py.py` points the generated models here (`customTypePath`);
`tests/workspace` checks the patterns stay equal to the schema's.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BeforeValidator, PlainSerializer, WithJsonSchema

PATTERNS: dict[str, tuple[str, int]] = {
    "DecimalString": (r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$", 40),
    "QuantityString": (r"^-?(0|[1-9][0-9]*)$", 21),
    "PositiveDecimalString": (r"^(0\.[0-9]*[1-9][0-9]*|[1-9][0-9]*(\.[0-9]+)?)$", 40),
    "NonNegativeQuantityString": (r"^(0|[1-9][0-9]*)$", 21),
}


def _strict(name: str) -> Any:
    pattern, max_length = PATTERNS[name]
    rx = re.compile(pattern)

    def check(v: Any) -> Decimal:
        if not isinstance(v, str):  # floats, ints, bools and Decimals are refused: JSON carries strings
            raise ValueError(f"{name}: a decimal string is required, got {type(v).__name__}")
        if len(v) > max_length or not rx.fullmatch(v):
            raise ValueError(f"{name}: {v!r} does not match {pattern} (max {max_length})")
        return Decimal(v)

    return Annotated[
        Decimal,
        BeforeValidator(check),
        PlainSerializer(lambda d: format(d, "f"), return_type=str),
        WithJsonSchema({"type": "string", "format": "decimal", "pattern": pattern, "maxLength": max_length}),
    ]


DecimalString = _strict("DecimalString")
QuantityString = _strict("QuantityString")
PositiveDecimalString = _strict("PositiveDecimalString")
NonNegativeQuantityString = _strict("NonNegativeQuantityString")
