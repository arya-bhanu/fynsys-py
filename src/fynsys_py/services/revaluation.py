"""Foreign currency revaluation: plan and post (Requirement 8).

For each Foreign_Currency_Account that is not an Investment_Account, the target
IDR value is the foreign balance times the Exchange_Rate on the revaluation date.
The difference against the IDR book balance is posted to a user-selected
Revenue or Expense account.

Functions take an open SQLAlchemy ``Session``. ``post_revaluation`` posts through
``post_journal_entry``, which commits each entry on its own.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import AccountType
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput
from fynsys_py.domain.revaluation import (
    RevaluationLine,
    revaluation_sides,
    target_idr_value,
)
from fynsys_py.repositories.models import Account, JournalEntry, JournalLine
from fynsys_py.services.currency import get_exchange_rate
from fynsys_py.services.posting import BASE_CURRENCY, post_journal_entry

EXCHANGE_ACCOUNT_TYPES = frozenset({AccountType.REVENUE, AccountType.EXPENSE})


def revaluation_plan(session: Session, as_of: date) -> list[RevaluationLine]:
    """Compute the revaluation difference of every in-scope foreign currency account.

    In scope: accounts whose currency is not IDR and that are not Investment_Accounts.
    Lines are returned for every such account, including those with a zero
    difference. Posting skips those lines.

    Raises:
        MissingRateError: a currency in scope has no Exchange_Rate on ``as_of``.
            Nothing is written, and the whole run is rejected (Requirement 8.5).
    """
    accounts = [
        account
        for account in session.scalars(
            select(Account)
            .where(Account.currency != BASE_CURRENCY)
            .order_by(Account.code)
        ).all()
        if not account.is_investment
    ]

    # Look up every rate before computing anything, so a missing rate rejects the run.
    rates = {
        currency: get_exchange_rate(session, currency, as_of)
        for currency in sorted({account.currency for account in accounts})
    }

    plan: list[RevaluationLine] = []
    for account in accounts:
        foreign_balance, book_idr = _balances_up_to(session, account, as_of)
        target_idr = target_idr_value(foreign_balance, rates[account.currency])
        plan.append(
            RevaluationLine(
                account_code=account.code,
                currency=account.currency,
                foreign_balance=foreign_balance,
                target_idr=target_idr,
                book_idr=book_idr,
                difference=target_idr - book_idr,
            )
        )
    return plan


def post_revaluation(
    session: Session,
    as_of: date,
    exchange_difference_account_code: str,
) -> list[JournalEntry]:
    """Post one Journal_Entry per account with a non-zero revaluation difference.

    Each entry is dated ``as_of`` and debits or credits the foreign account by the
    difference, with the offsetting side on the exchange difference account. The
    entry's foreign-currency line stores ``foreign_amount = 0``. A revaluation
    changes the IDR value and not the foreign quantity, so this keeps the foreign
    balance unchanged. A second run on the same date then posts nothing.

    Every check runs before the first write. If a later entry in the run fails,
    the earlier entries stay posted. Running again posts only the remaining
    differences.

    Args:
        session: Open session. Each posted entry commits.
        as_of: Revaluation date. The exchange rate for this date must exist.
        exchange_difference_account_code: Revenue or Expense account that receives
            the other side. It must be an IDR account.

    Returns:
        The entries posted. Empty when no difference is non-zero.

    Raises:
        MissingRateError: a currency in scope has no rate on ``as_of``.
        DomainError: ``account_not_found``, ``exchange_account_type_invalid``, or
            ``exchange_account_must_be_base_currency``.
    """
    exchange_account = _load_exchange_account(session, exchange_difference_account_code)
    plan = revaluation_plan(session, as_of)

    entries: list[JournalEntry] = []
    for line in plan:
        if line.difference == 0:
            continue

        foreign_side, exchange_side = revaluation_sides(line.difference)
        amount = abs(line.difference)
        lines = [
            LineInput(account_code=line.account_code, side=foreign_side, amount=amount),
            LineInput(account_code=exchange_account.code, side=exchange_side, amount=amount),
        ]
        entry = post_journal_entry(
            session,
            as_of,
            f"Revaluation {line.currency} account {line.account_code} as of {as_of.isoformat()}",
            lines,
            after_write=_zero_foreign_amount_for(session, line.account_code),
        )
        entries.append(entry)
    return entries


def _balances_up_to(session: Session, account: Account, as_of: date) -> tuple[Decimal, Decimal]:
    """Return ``(foreign_balance, book_idr)`` for ``account`` on or before ``as_of``.

    Sums run in Python over exact Decimal values, so SQL float storage on some
    dialects does not affect the result.
    """
    rows = session.execute(
        select(JournalLine.debit, JournalLine.credit, JournalLine.foreign_amount)
        .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
        .where(
            JournalLine.account_id == account.id,
            JournalEntry.posting_date <= as_of,
        )
    ).all()

    foreign_balance = Decimal("0")
    book_idr = Decimal("0")
    for debit, credit, foreign_amount in rows:
        book_idr += debit - credit
        if foreign_amount is not None:
            foreign_balance += foreign_amount
    return foreign_balance, book_idr


def _load_exchange_account(session: Session, code: str) -> Account:
    account = session.scalar(select(Account).where(Account.code == code))
    if account is None:
        raise DomainError(
            "account_not_found",
            f"Account {code} does not exist.",
            {"account_code": code},
        )
    if AccountType(account.account_type) not in EXCHANGE_ACCOUNT_TYPES:
        raise DomainError(
            "exchange_account_type_invalid",
            f"Account {code} must be a Revenue or Expense account for exchange differences.",
            {"account_code": code, "account_type": account.account_type},
        )
    # A foreign-currency exchange account would take a foreign_amount on the revaluation
    # line and change that account's foreign balance, so it is not allowed.
    if account.currency != BASE_CURRENCY:
        raise DomainError(
            "exchange_account_must_be_base_currency",
            f"Account {code} must be an IDR account to receive exchange differences.",
            {"account_code": code, "currency": account.currency},
        )
    return account


def _zero_foreign_amount_for(session: Session, account_code: str) -> Callable[[JournalEntry], None]:
    """Build an ``after_write`` hook that sets the revaluation line's foreign amount to zero.

    ``post_journal_entry`` derives ``foreign_amount`` from the IDR amount, which
    would count the revaluation as a change in foreign quantity. The hook runs
    after the lines are flushed and before commit, inside the same transaction.
    """

    def _hook(entry: JournalEntry) -> None:
        lines = session.scalars(
            select(JournalLine)
            .join(Account, JournalLine.account_id == Account.id)
            .where(JournalLine.entry_id == entry.id, Account.code == account_code)
        ).all()
        for line in lines:
            line.foreign_amount = Decimal("0")

    return _hook
