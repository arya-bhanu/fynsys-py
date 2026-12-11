"""Investment purchase rules (Requirements 9.1 to 9.3).

The functions here are pure: no database access and no I/O. Storage and
posting live in ``fynsys_py.services.investments``.

All amounts are ``Decimal``. IDR amounts have at most two decimal places, and
units use six.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

from fynsys_py.domain.errors import DomainError

UNITS_QUANTUM = Decimal("0.000001")
IDR_SCALE = 2
# Enough digits that the division is exact before the final rounding step.
_DIVISION_PRECISION = 50


@dataclass(frozen=True)
class InvestmentPurchase:
    """Input for recording one purchase of investment units.

    ``acquisition_cost_idr`` is the IDR paid for the units and must be > 0.
    ``transaction_fee_idr`` is the purchase fee, booked as an expense, and must be >= 0.
    """

    investment_account_code: str
    cash_account_code: str
    fee_expense_account_code: str
    purchase_date: date
    acquisition_cost_idr: Decimal
    transaction_fee_idr: Decimal


def validate_purchase_amounts(acquisition_cost_idr: Decimal, transaction_fee_idr: Decimal) -> None:
    """Reject amounts that cannot form a valid purchase (Requirement 9.3).

    Raises:
        DomainError: ``invalid_purchase_amount`` when the acquisition cost is not
            greater than zero, the fee is negative, either value is not a finite
            ``Decimal``, or either value has more than two decimal places.
    """
    _check_idr_amount("acquisition_cost", acquisition_cost_idr)
    _check_idr_amount("transaction_fee", transaction_fee_idr)

    if acquisition_cost_idr <= 0:
        raise DomainError(
            "invalid_purchase_amount",
            "Acquisition cost must be greater than zero.",
            {"acquisition_cost": str(acquisition_cost_idr)},
        )
    if transaction_fee_idr < 0:
        raise DomainError(
            "invalid_purchase_amount",
            "Transaction fee must not be negative.",
            {"transaction_fee": str(transaction_fee_idr)},
        )


def compute_units(acquisition_cost_idr: Decimal, unit_price: Decimal, rate: Decimal) -> Decimal:
    """Return the number of units bought: cost / (unit price × exchange rate).

    The result is quantized to six decimal places with ROUND_HALF_UP
    (Requirement 9.2). ``unit_price`` is in the investment currency and ``rate``
    is IDR per one unit of that currency.

    Raises:
        ValueError: ``unit_price`` or ``rate`` is not positive. Callers must
            check these values before calling.
        DomainError: ``invalid_purchase_amount`` when the rounded units are zero.
    """
    if unit_price <= 0:
        raise ValueError("Unit price must be positive.")
    if rate <= 0:
        raise ValueError("Exchange rate must be positive.")

    with localcontext() as ctx:
        ctx.prec = _DIVISION_PRECISION
        units = (Decimal(acquisition_cost_idr) / (Decimal(unit_price) * Decimal(rate))).quantize(
            UNITS_QUANTUM, rounding=ROUND_HALF_UP
        )

    if units <= 0:
        raise DomainError(
            "invalid_purchase_amount",
            "The purchase is too small to buy any units at this price and rate.",
            {"acquisition_cost": str(acquisition_cost_idr)},
        )
    return units


def _check_idr_amount(name: str, value: Decimal) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise DomainError(
            "invalid_purchase_amount",
            f"{name} must be a finite decimal number.",
            {name: str(value)},
        )
    if value.as_tuple().exponent < -IDR_SCALE:
        raise DomainError(
            "invalid_purchase_amount",
            f"{name} must have at most {IDR_SCALE} decimal places.",
            {name: str(value)},
        )
