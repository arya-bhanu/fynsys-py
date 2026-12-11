"""Balance sheet service: reads posted journal lines and builds the report (Requirement 6).

Read-only. No rows are written, so no transaction is opened here.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import AccountType, Classification
from fynsys_py.domain.balance_sheet import BalanceSheet, LineBalance, build_balance_sheet
from fynsys_py.repositories.models import Account, JournalEntry, JournalLine


def fetch_line_balances(session: Session, as_of: date) -> list[LineBalance]:
    """Return every journal line posted on or before ``as_of``.

    Each line carries the classification stored on the line, so overrides are used
    (Requirement 6.6). Amounts are read as ``Decimal``.
    """
    rows = session.execute(
        select(
            Account.account_type,
            JournalLine.classification,
            JournalLine.debit,
            JournalLine.credit,
        )
        .select_from(JournalLine)
        .join(Account, Account.id == JournalLine.account_id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalEntry.posting_date <= as_of)
    ).all()

    return [
        LineBalance(
            account_type=AccountType(row.account_type),
            classification=(
                Classification(row.classification) if row.classification is not None else None
            ),
            debit=row.debit,
            credit=row.credit,
        )
        for row in rows
    ]


def get_balance_sheet(session: Session, as_of: date) -> BalanceSheet:
    """Build the balance sheet at ``as_of`` from posted journal lines.

    The result is returned even when the books are out of balance. Check
    ``is_balanced`` and ``imbalance`` to show the warning (Requirement 6.5).
    """
    return build_balance_sheet(as_of, fetch_line_balances(session, as_of))
