"""Period summary service: reads posted journal lines for a date range (Requirement 3.3).

Read-only. No rows are written, so no transaction is opened here.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import AccountType
from fynsys_py.domain.period_summary import PeriodLine, PeriodSummary, build_period_summary, validate_period
from fynsys_py.repositories.models import Account, JournalEntry, JournalLine


def fetch_period_lines(session: Session, start: date, end: date) -> list[PeriodLine]:
    """Return every journal line whose entry posting date is within ``start`` to ``end``.

    Both bounds are included. Each line is joined to its account so the caller
    gets the account code, name, and type. Amounts are read as ``Decimal``.
    """
    rows = session.execute(
        select(
            Account.code,
            Account.name,
            Account.account_type,
            JournalLine.debit,
            JournalLine.credit,
        )
        .select_from(JournalLine)
        .join(Account, Account.id == JournalLine.account_id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalEntry.posting_date.between(start, end))
    ).all()

    return [
        PeriodLine(
            account_code=row.code,
            account_name=row.name,
            account_type=AccountType(row.account_type),
            debit=row.debit,
            credit=row.credit,
        )
        for row in rows
    ]


def summarize_period(session: Session, start: date, end: date) -> PeriodSummary:
    """Total debit, credit, and the Revenue and Expense per account for ``start`` to ``end``.

    Raises:
        DomainError: ``invalid_period`` when ``start`` is later than ``end``.
    """
    validate_period(start, end)
    return build_period_summary(start, end, fetch_period_lines(session, start, end))
