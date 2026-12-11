"""Investment valuation: read lots, prices, and rates, then value each lot (Requirements 9.6 to 9.8).

This module only reads. Posting the valuation difference to the journal is
handled by a later task. Functions take an open SQLAlchemy ``Session``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.currency import MissingRateError
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.valuation import LotValuation, value_lot
from fynsys_py.repositories.models import Account, InvestmentLot, UnitPrice
from fynsys_py.services.currency import get_exchange_rate


def valuate_investment(session: Session, account_code: str, as_of: date) -> list[LotValuation]:
    """Value every lot of an investment account on ``as_of``.

    Only lots bought on or before ``as_of`` are included. The unit price for
    ``as_of`` and the exchange rate for ``as_of`` must both exist, even when
    the account has no lots yet (Requirement 9.7).

    Args:
        session: Open SQLAlchemy session. Nothing is written.
        account_code: Code of an investment account.
        as_of: Valuation date.

    Returns:
        One ``LotValuation`` per lot, ordered by lot id.

    Raises:
        DomainError: ``account_not_found`` when no account has the code,
            ``not_investment_account`` when the account is not an investment, or
            ``price_or_rate_missing`` when the unit price or exchange rate is not
            stored for ``as_of``. The ``missing`` detail lists each absent value.
    """
    account = session.scalar(select(Account).where(Account.code == account_code))
    if account is None:
        raise DomainError(
            "account_not_found",
            f"Account {account_code} does not exist.",
            {"account_code": account_code},
        )
    if not account.is_investment:
        raise DomainError(
            "not_investment_account",
            f"Account {account_code} is not an investment account.",
            {"account_code": account_code},
        )

    unit_price = _unit_price_on(session, account.id, as_of)
    rate = _rate_on(session, account.currency, as_of)

    missing = []
    if unit_price is None:
        missing.append("unit_price")
    if rate is None:
        missing.append("exchange_rate")
    if missing:
        raise DomainError(
            "price_or_rate_missing",
            f"Missing {' and '.join(missing)} for {account_code} on {as_of.isoformat()}.",
            {
                "account_code": account_code,
                "date": as_of.isoformat(),
                "missing": missing,
                "currency": account.currency,
            },
        )

    lots = session.scalars(
        select(InvestmentLot)
        .where(
            InvestmentLot.account_id == account.id,
            InvestmentLot.purchase_date <= as_of,
        )
        .order_by(InvestmentLot.id)
    ).all()

    return [
        value_lot(
            lot_id=lot.id,
            units=lot.units,
            acquisition_cost_idr=lot.acquisition_cost,
            purchase_unit_price=lot.purchase_unit_price,
            valuation_unit_price=unit_price,
            valuation_rate=rate,
        )
        for lot in lots
    ]


def _unit_price_on(session: Session, account_id: int, on: date) -> Decimal | None:
    return session.scalar(
        select(UnitPrice.unit_price).where(
            UnitPrice.account_id == account_id,
            UnitPrice.price_date == on,
        )
    )


def _rate_on(session: Session, currency: str, on: date) -> Decimal | None:
    try:
        return get_exchange_rate(session, currency, on)
    except MissingRateError:
        return None
