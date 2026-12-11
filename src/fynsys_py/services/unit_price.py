"""Unit price storage for investment accounts (Requirements 9.4 and 9.5).

Each write runs in one database transaction. A duplicate (account, price date)
is rejected and the existing price row is left unchanged.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Account, UnitPrice


def save_unit_price(
    session: Session,
    account_code: str,
    unit_price_usd: Decimal,
    price_date: date | None = None,
) -> UnitPrice:
    """Save the unit price of an investment account for one date.

    Args:
        session: Open SQLAlchemy session. The function commits on success and
            rolls back its own write on failure.
        account_code: Code of an investment account.
        unit_price_usd: Price of one unit, in the account currency. Must be > 0.
        price_date: Date of the price. Defaults to the system date.

    Returns:
        The stored ``UnitPrice`` row.

    Raises:
        DomainError: ``account_not_found`` when no account has the code,
            ``not_investment_account`` when the account is not an investment,
            ``unit_price_must_be_positive`` when the price is not > 0, and
            ``unit_price_exists`` when a price already exists for that date.
    """
    if price_date is None:
        price_date = date.today()

    if unit_price_usd <= 0:
        raise DomainError(
            "unit_price_must_be_positive",
            "Unit price must be greater than zero.",
            {"account_code": account_code, "unit_price": str(unit_price_usd)},
        )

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

    existing = _find_price(session, account.id, price_date)
    if existing is not None:
        raise _duplicate_error(account_code, price_date, existing)

    row = UnitPrice(account_id=account.id, price_date=price_date, unit_price=unit_price_usd)
    try:
        # Savepoint: a failed insert rolls back only this write, not the caller's work.
        with session.begin_nested():
            session.add(row)
    except IntegrityError:
        existing = _find_price(session, account.id, price_date)
        if existing is None:
            raise
        raise _duplicate_error(account_code, price_date, existing) from None

    session.commit()
    return row


def _find_price(session: Session, account_id: int, price_date: date) -> UnitPrice | None:
    return session.scalar(
        select(UnitPrice).where(
            UnitPrice.account_id == account_id,
            UnitPrice.price_date == price_date,
        )
    )


def _duplicate_error(account_code: str, price_date: date, existing: UnitPrice) -> DomainError:
    return DomainError(
        "unit_price_exists",
        f"A unit price for account {account_code} on {price_date.isoformat()} already exists.",
        {
            "account_code": account_code,
            "price_date": price_date.isoformat(),
            "existing_unit_price": str(existing.unit_price),
        },
    )
