"""Investment purchase service (Requirements 9.1, 9.2, 9.3, and 9.7).

The purchase journal entry and its Investment_Lot are written in one
transaction. Every rule is checked before the first write, so a rejected
purchase writes no entry and no lot.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import AccountType
from fynsys_py.domain.currency import MissingRateError
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.investments import (
    InvestmentPurchase,
    compute_units,
    validate_purchase_amounts,
)
from fynsys_py.domain.journal import LineInput
from fynsys_py.repositories.models import Account, InvestmentLot, UnitPrice
from fynsys_py.services.currency import get_exchange_rate
from fynsys_py.services.posting import BASE_CURRENCY, post_journal_entry


def record_investment_purchase(session: Session, purchase: InvestmentPurchase) -> InvestmentLot:
    """Record a purchase of investment units and store its lot.

    The journal entry debits the investment account with the acquisition cost,
    debits the fee expense account with the transaction fee (skipped when the
    fee is zero), and credits the cash account with the sum of both.

    Args:
        session: Open SQLAlchemy session. The function commits on success and
            rolls back on failure.
        purchase: Account codes, purchase date, acquisition cost, and fee.

    Returns:
        The stored ``InvestmentLot``. Its ``journal_entry_id`` points to the purchase entry.

    Raises:
        DomainError: ``invalid_purchase_amount`` (Requirement 9.3),
            ``account_not_found``, ``not_investment_account``,
            ``investment_requires_foreign_currency``, ``cash_account_not_asset``,
            ``fee_account_not_expense``, ``purchase_accounts_must_differ``, or
            ``price_or_rate_missing`` when the unit price or exchange rate is
            not stored for the purchase date (Requirement 9.7).
        UnbalancedEntryError: not raised in practice, because the lines balance
            by construction.
    """
    validate_purchase_amounts(purchase.acquisition_cost_idr, purchase.transaction_fee_idr)

    investment, cash, fee_account = _load_purchase_accounts(session, purchase)

    unit_price = _unit_price_on(session, investment, purchase.purchase_date)
    rate = _rate_on(session, investment.currency, purchase)

    units = compute_units(purchase.acquisition_cost_idr, unit_price, rate)
    total_paid = purchase.acquisition_cost_idr + purchase.transaction_fee_idr

    lines = [
        LineInput(
            account_code=investment.code,
            side="debit",
            amount=purchase.acquisition_cost_idr,
        ),
    ]
    if purchase.transaction_fee_idr > 0:
        lines.append(
            LineInput(
                account_code=fee_account.code,
                side="debit",
                amount=purchase.transaction_fee_idr,
            )
        )
    lines.append(LineInput(account_code=cash.code, side="credit", amount=total_paid))

    stored_lots: list[InvestmentLot] = []

    def store_lot(entry) -> None:
        # Runs inside post_journal_entry's transaction, so the lot commits with the entry.
        lot = InvestmentLot(
            account_id=investment.id,
            journal_entry_id=entry.id,
            purchase_date=purchase.purchase_date,
            units=units,
            acquisition_cost=purchase.acquisition_cost_idr,
            transaction_fee=purchase.transaction_fee_idr,
            purchase_unit_price=unit_price,
            purchase_rate=rate,
        )
        session.add(lot)
        session.flush()
        stored_lots.append(lot)

    post_journal_entry(
        session,
        purchase.purchase_date,
        f"Purchase {investment.code} {investment.name}",
        lines,
        after_write=store_lot,
    )
    return stored_lots[0]


def _load_purchase_accounts(
    session: Session, purchase: InvestmentPurchase
) -> tuple[Account, Account, Account]:
    """Return the investment, cash, and fee accounts after checking their types."""
    codes = {
        purchase.investment_account_code,
        purchase.cash_account_code,
        purchase.fee_expense_account_code,
    }
    if len(codes) < 3:
        raise DomainError(
            "purchase_accounts_must_differ",
            "The investment, cash, and fee accounts must be three different accounts.",
            {
                "investment_account_code": purchase.investment_account_code,
                "cash_account_code": purchase.cash_account_code,
                "fee_expense_account_code": purchase.fee_expense_account_code,
            },
        )

    rows = session.scalars(select(Account).where(Account.code.in_(codes))).all()
    by_code = {row.code: row for row in rows}
    missing = sorted(codes - by_code.keys())
    if missing:
        raise DomainError(
            "account_not_found",
            f"Account(s) not found: {', '.join(missing)}.",
            {"account_codes": missing},
        )

    investment = by_code[purchase.investment_account_code]
    cash = by_code[purchase.cash_account_code]
    fee_account = by_code[purchase.fee_expense_account_code]

    if not investment.is_investment:
        raise DomainError(
            "not_investment_account",
            f"Account {investment.code} is not an investment account.",
            {"account_code": investment.code},
        )
    if investment.currency == BASE_CURRENCY:
        raise DomainError(
            "investment_requires_foreign_currency",
            f"Investment account {investment.code} must be in a foreign currency.",
            {"account_code": investment.code, "currency": investment.currency},
        )
    if cash.account_type != AccountType.ASSET.value:
        raise DomainError(
            "cash_account_not_asset",
            f"Account {cash.code} must be an asset account to pay for the purchase.",
            {"account_code": cash.code, "account_type": cash.account_type},
        )
    if fee_account.account_type != AccountType.EXPENSE.value:
        raise DomainError(
            "fee_account_not_expense",
            f"Account {fee_account.code} must be an expense account for the fee.",
            {"account_code": fee_account.code, "account_type": fee_account.account_type},
        )

    return investment, cash, fee_account


def _unit_price_on(session: Session, investment: Account, on) -> Decimal:
    """Return the unit price stored for the date, or raise ``price_or_rate_missing``."""
    price = session.scalar(
        select(UnitPrice.unit_price).where(
            UnitPrice.account_id == investment.id,
            UnitPrice.price_date == on,
        )
    )
    if price is None:
        raise DomainError(
            "price_or_rate_missing",
            f"No unit price for {investment.code} on {on.isoformat()}.",
            {
                "account_code": investment.code,
                "date": on.isoformat(),
                "missing": ["unit_price"],
            },
        )
    return price


def _rate_on(session: Session, currency: str, purchase: InvestmentPurchase) -> Decimal:
    """Return the exchange rate for the purchase date, or raise ``price_or_rate_missing``."""
    try:
        return get_exchange_rate(session, currency, purchase.purchase_date)
    except MissingRateError as exc:
        raise DomainError(
            "price_or_rate_missing",
            f"No exchange rate for {currency} on {purchase.purchase_date.isoformat()}.",
            {
                "account_code": purchase.investment_account_code,
                "date": purchase.purchase_date.isoformat(),
                "missing": ["exchange_rate"],
                "currency": currency,
            },
        ) from exc
