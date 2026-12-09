"""Numeri letti dal JSON dei `Job` (code review, 9/12: una sola funzione per web e db)."""

from decimal import Decimal

import pytest
from spesometro_core.numeri import decimale_dal_json


@pytest.mark.parametrize(
    ("valore", "atteso"),
    [
        ("0.0042", Decimal("0.0042")),
        (12.5, Decimal("12.5")),
        (3, Decimal("3")),
        (None, None),
        (True, None),
        ("abc", None),
        ("NaN", None),
        ("Infinity", None),
        ({"x": 1}, None),
    ],
)
def test_decimale_dal_json(valore: object, atteso: Decimal | None) -> None:
    assert decimale_dal_json(valore) == atteso
