"""Pure rules for investment purchases (Requirements 9.2 and 9.3)."""

from decimal import Decimal

import pytest

from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.investments import compute_units, validate_purchase_amounts


def test_units_are_cost_divided_by_price_times_rate_rounded_to_six_decimals():
    # 1,000,000 / (100 * 15,000) = 0.6666666... -> 0.666667
    assert compute_units(Decimal("1000000.00"), Decimal("100"), Decimal("15000")) == Decimal(
        "0.666667"
    )


def test_units_exact_division_keeps_all_digits():
    assert compute_units(Decimal("1500000.00"), Decimal("100"), Decimal("15000")) == Decimal(
        "1.000000"
    )


def test_units_round_half_up_at_the_seventh_decimal():
    # Exactly half of the last kept digit rounds up.
    assert compute_units(Decimal("1.0000005"), Decimal("1"), Decimal("1")) == Decimal("1.000001")


@pytest.mark.parametrize(("price", "rate"), [(Decimal("0"), Decimal("1")), (Decimal("1"), Decimal("-1"))])
def test_units_reject_non_positive_price_or_rate(price, rate):
    with pytest.raises(ValueError):
        compute_units(Decimal("100.00"), price, rate)


def test_units_that_round_to_zero_are_rejected():
    with pytest.raises(DomainError) as excinfo:
        compute_units(Decimal("0.01"), Decimal("1000000"), Decimal("1000000"))

    assert excinfo.value.code == "invalid_purchase_amount"


@pytest.mark.parametrize(
    ("cost", "fee"),
    [
        (Decimal("0"), Decimal("0")),
        (Decimal("-1.00"), Decimal("0")),
        (Decimal("1000.00"), Decimal("-0.01")),
        (Decimal("1000.001"), Decimal("0")),
        (Decimal("NaN"), Decimal("0")),
    ],
)
def test_invalid_purchase_amounts_are_rejected(cost, fee):
    with pytest.raises(DomainError) as excinfo:
        validate_purchase_amounts(cost, fee)

    assert excinfo.value.code == "invalid_purchase_amount"


def test_zero_fee_with_positive_cost_is_valid():
    validate_purchase_amounts(Decimal("1000.00"), Decimal("0"))
