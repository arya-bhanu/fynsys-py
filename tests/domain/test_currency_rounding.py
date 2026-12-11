"""Unit tests for the pure foreign amount conversion (Requirement 7.6)."""

from datetime import date
from decimal import Decimal

import pytest

from fynsys_py.domain.currency import MissingRateError, to_foreign_amount
from fynsys_py.domain.errors import DomainError


def test_divides_idr_by_rate_exactly() -> None:
    assert to_foreign_amount(Decimal("15000.00"), Decimal("15000.000000")) == Decimal("1.000000")


def test_result_has_six_decimal_places() -> None:
    result = to_foreign_amount(Decimal("1000000000000.00"), Decimal("15000.000000"))

    assert result == Decimal("66666666.666667")
    assert result.as_tuple().exponent == -6


def test_rounds_half_up_not_to_even() -> None:
    # 0.05 / 6.4 = 0.0078125 exactly. Round half up gives 0.007813, while
    # banker's rounding would give 0.007812.
    assert to_foreign_amount(Decimal("0.05"), Decimal("6.4")) == Decimal("0.007813")


def test_rate_must_be_positive() -> None:
    with pytest.raises(ValueError):
        to_foreign_amount(Decimal("100.00"), Decimal("0"))


def test_missing_rate_error_carries_currency_and_date() -> None:
    error = MissingRateError("USD", date(2026, 12, 11))

    assert isinstance(error, DomainError)
    assert error.code == "exchange_rate_missing"
    assert error.details == {"currency": "USD", "rate_date": "2026-12-11"}
