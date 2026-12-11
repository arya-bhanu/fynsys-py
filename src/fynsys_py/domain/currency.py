"""Currency conversion rules and exchange rate errors (Requirement 7).

The conversion function is pure. Storage lives in ``fynsys_py.services.currency``.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

from fynsys_py.domain.errors import DomainError

FOREIGN_AMOUNT_QUANTUM = Decimal("0.000001")

# Enough digits that the division is exact for any realistic IDR amount and rate
# before the final rounding step, so the rounding is not affected by precision.
_DIVISION_PRECISION = 50


class MissingRateError(DomainError):
    """No Exchange_Rate is stored for a currency on the requested date (Requirement 7.7)."""

    def __init__(self, currency: str, on: date) -> None:
        super().__init__(
            "exchange_rate_missing",
            f"No exchange rate for {currency} on {on.isoformat()}.",
            {"currency": currency, "rate_date": on.isoformat()},
        )


class DuplicateExchangeRateError(DomainError):
    """An Exchange_Rate already exists for this currency and date (Requirement 7.4)."""

    def __init__(self, currency: str, rate_date: date) -> None:
        super().__init__(
            "exchange_rate_exists",
            f"An exchange rate for {currency} on {rate_date.isoformat()} already exists.",
            {"currency": currency, "rate_date": rate_date.isoformat()},
        )


def to_foreign_amount(idr_amount: Decimal, rate: Decimal) -> Decimal:
    """Convert an IDR amount to a foreign-currency amount.

    The result is ``idr_amount / rate`` quantized to 6 decimal places with
    ROUND_HALF_UP (Requirement 7.6).

    Raises:
        ValueError: if ``rate`` is not positive.
    """
    if rate <= 0:
        raise ValueError("Exchange rate must be positive.")

    with localcontext() as ctx:
        ctx.prec = _DIVISION_PRECISION
        quotient = Decimal(idr_amount) / Decimal(rate)
        return quotient.quantize(FOREIGN_AMOUNT_QUANTUM, rounding=ROUND_HALF_UP)
