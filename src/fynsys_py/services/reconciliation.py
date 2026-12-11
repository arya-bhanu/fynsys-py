"""Database reads and persisted recalculation for reconciliation (Requirement 4).

Functions take an open SQLAlchemy ``Session``. They flush but do not commit,
so the caller controls the transaction boundary.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import AccountType
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.reconciliation import (
    LedgerLine,
    book_balance,
    reconciliation_difference,
    reconciliation_status,
)
from fynsys_py.repositories.models import Account, JournalEntry, JournalLine, Reconciliation


def get_book_balance(session: Session, account_id: int, as_of: date) -> Decimal:
    """Return the book balance of an Asset account on ``as_of`` (Requirement 4.1).

    Raises:
        DomainError: ``account_not_found`` when no account has ``account_id``.
        DomainError: ``reconciliation_requires_asset`` when the account is not an Asset.
    """
    account = session.get(Account, account_id)
    if account is None:
        raise DomainError(
            "account_not_found",
            f"Account {account_id} does not exist.",
            {"account_id": account_id},
        )
    if account.account_type != AccountType.ASSET:
        raise DomainError(
            "reconciliation_requires_asset",
            f"Account {account.code} is not an asset account and cannot be reconciled.",
            {"account_id": account_id, "account_type": account.account_type},
        )

    rows = session.execute(
        select(JournalLine.debit, JournalLine.credit, JournalEntry.posting_date)
        .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
        .where(
            JournalLine.account_id == account_id,
            JournalEntry.posting_date <= as_of,
        )
    ).all()
    lines = (
        LedgerLine(posting_date=posting_date, debit=debit, credit=credit)
        for debit, credit, posting_date in rows
    )
    return book_balance(lines, as_of)


def recalculate_reconciliation(session: Session, reconciliation: Reconciliation) -> Reconciliation:
    """Recompute book balance, difference, and status, and store them on the row.

    The external balance and as-of date on the row are the inputs. This is the
    step that runs again after an Adjustment is posted (Requirement 5.5).
    """
    book = get_book_balance(session, reconciliation.account_id, reconciliation.as_of_date)
    difference = reconciliation_difference(reconciliation.external_balance, book)

    reconciliation.book_balance = book
    reconciliation.difference = difference
    reconciliation.status = reconciliation_status(difference)
    session.flush()
    return reconciliation
