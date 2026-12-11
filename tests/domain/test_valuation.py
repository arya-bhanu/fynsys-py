"""Unit tests for the investment lot valuation math (Requirements 9.6 and 9.8).

Pure functions, so no database is involved.
"""

from decimal import Decimal

import pytest

from fynsys_py.domain.valuation import value_lot


def test_gain_splits_into_price_and_currency_effects():
    result = value_lot(
        lot_id=7,
        units=Decimal("1.000000"),
        acquisition_cost_idr=Decimal("1500000.00"),
        purchase_unit_price=Decimal("100.000000"),
        valuation_unit_price=Decimal("120.000000"),
        valuation_rate=Decimal("16000.000000"),
    )

    assert result.lot_id == 7
    assert result.market_value_idr == Decimal("1920000.00")
    assert result.acquisition_cost_idr == Decimal("1500000.00")
    assert result.unrealized_gain_idr == Decimal("420000.00")
    assert result.price_effect_idr == Decimal("320000.00")
    assert result.currency_effect_idr == Decimal("100000.00")


def test_loss_is_negative_and_currency_effect_can_be_zero():
    result = value_lot(
        lot_id=1,
        units=Decimal("1.000000"),
        acquisition_cost_idr=Decimal("1500000.00"),
        purchase_unit_price=Decimal("100.000000"),
        valuation_unit_price=Decimal("80.000000"),
        valuation_rate=Decimal("15000.000000"),
    )

    assert result.market_value_idr == Decimal("1200000.00")
    assert result.unrealized_gain_idr == Decimal("-300000.00")
    assert result.price_effect_idr == Decimal("-300000.00")
    assert result.currency_effect_idr == Decimal("0.00")


def test_market_value_uses_units_multiplied_by_price_and_rate():
    result = value_lot(
        lot_id=1,
        units=Decimal("0.666667"),
        acquisition_cost_idr=Decimal("1000000.00"),
        purchase_unit_price=Decimal("100.000000"),
        valuation_unit_price=Decimal("100.000000"),
        valuation_rate=Decimal("15000.000000"),
    )

    # 0.666667 x 100 x 15000 = 1000000.50, so the lot shows a 0.50 gain from unit rounding.
    assert result.market_value_idr == Decimal("1000000.50")
    assert result.price_effect_idr == Decimal("0.00")
    assert result.currency_effect_idr == Decimal("0.50")


def test_half_cent_rounds_up_for_market_value_and_price_effect():
    result = value_lot(
        lot_id=1,
        units=Decimal("1.000000"),
        acquisition_cost_idr=Decimal("0.10"),
        purchase_unit_price=Decimal("0.100000"),
        valuation_unit_price=Decimal("0.125000"),
        valuation_rate=Decimal("1.000000"),
    )

    # Market value 0.125 rounds to 0.13. Price effect 0.025 rounds to 0.03.
    assert result.market_value_idr == Decimal("0.13")
    assert result.unrealized_gain_idr == Decimal("0.03")
    assert result.price_effect_idr == Decimal("0.03")
    assert result.currency_effect_idr == Decimal("0.00")


@pytest.mark.parametrize(
    "overrides",
    [
        {"units": Decimal("0")},
        {"valuation_unit_price": Decimal("0")},
        {"valuation_rate": Decimal("-1")},
    ],
)
def test_non_positive_inputs_are_rejected(overrides):
    values = {
        "lot_id": 1,
        "units": Decimal("1.000000"),
        "acquisition_cost_idr": Decimal("1500000.00"),
        "purchase_unit_price": Decimal("100.000000"),
        "valuation_unit_price": Decimal("120.000000"),
        "valuation_rate": Decimal("16000.000000"),
    }
    values.update(overrides)

    with pytest.raises(ValueError):
        value_lot(**values)
