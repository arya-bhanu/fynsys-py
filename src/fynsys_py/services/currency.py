"""Exchange rate storage and lookup (Requirement 7).

Functions take an open SQLAlchemy ``Session``. They flush but do not commit,
so the caller controls the transaction boundary.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fynsys_py.domain.currency import (
    DuplicateExchangeRateError,
    MissingRateError,
)
from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import ExchangeRate


def save_exchange_rate(
    session: Session,
    currency: str,
    idr_per_unit: Decimal,
    rate_date: date | None = None,
) -> ExchangeRate:
    """Store the IDR value of one unit of ``currency`` for ``rate_date``.

    ``rate_date`` defaults to the system date (Requirement 7.5). A second rate
    for the same currency and date is rejected and the existing rate is kept
    (Requirement 7.4).

    Raises:
        DomainError: ``amount_must_be_positive`` when ``idr_per_unit`` is not positive.
        DuplicateExchangeRateError: when the currency and date already have a rate.
    """
    if idr_per_unit <= 0:
        raise DomainError(
            "amount_must_be_positive",
            "Exchange rate must be greater than zero.",
            {"idr_per_unit": str(idr_per_unit)},
        )

    if rate_date is None:
        rate_date = date.today()

    existing = session.scalar(
        select(ExchangeRate.id).where(
            ExchangeRate.currency == currency,
            ExchangeRate.rate_date == rate_date,
        )
    )
    if existing is not None:
        raise DuplicateExchangeRateError(currency, rate_date)

    rate = ExchangeRate(currency=currency, rate_date=rate_date, idr_per_unit=idr_per_unit)
    # A savepoint keeps the caller's transaction usable if a concurrent insert
    # wins the unique constraint between the check above and this flush.
    try:
        with session.begin_nested():
            session.add(rate)
            session.flush()
    except IntegrityError as exc:
        raise DuplicateExchangeRateError(currency, rate_date) from exc
    return rate


def get_exchange_rate(session: Session, currency: str, on: date) -> Decimal:
    """Return the IDR per unit of ``currency`` stored for the date ``on``.

    Raises:
        MissingRateError: when no rate is stored for that currency and date.
    """
    idr_per_unit = session.scalar(
        select(ExchangeRate.idr_per_unit).where(
            ExchangeRate.currency == currency,
            ExchangeRate.rate_date == on,
        )
    )
    if idr_per_unit is None:
        raise MissingRateError(currency, on)
    return idr_per_unit
