from decimal import Decimal

import pytest

from app.libs.allocation_report.capital import CapitalBelowMinimum, split_capital

MIN = Decimal("500000")


def test_single_account_gets_everything():
    assert split_capital(Decimal("750000"), ["U1"], MIN) == {"U1": Decimal("750000")}


def test_minimum_each_and_remainder_on_first():
    out = split_capital(Decimal("2000000"), ["U1", "U2", "U3"], MIN)
    assert out == {"U1": Decimal("1000000"), "U2": MIN, "U3": MIN}
    assert sum(out.values()) == Decimal("2000000")


def test_too_little_raises():
    with pytest.raises(CapitalBelowMinimum):
        split_capital(Decimal("999999"), ["U1", "U2"], MIN)
