"""Account search and recently used accounts (Requirements 12.1 to 12.3, 12.6, 12.7, 13.3).

Both functions are read-only. Results are ``Account`` rows. API responses wrap
each account in ``AccountRef`` so the GL code and account name always travel
together (Requirement 12.7).
"""

from __future__ import annotations

from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Account, JournalEntry, JournalLine

SEARCH_LIMIT_MAX = 20
RECENT_LIMIT = 10


class AccountRef(BaseModel):
    """GL code and account name, always returned together (Requirement 12.7)."""

    gl: str
    account_name: str


def to_account_ref(account: Account) -> AccountRef:
    """Build the ``AccountRef`` response object for an account."""
    return AccountRef(gl=account.code, account_name=account.name)


def search_accounts(
    session: Session,
    query: str,
    limit: int = SEARCH_LIMIT_MAX,
    cash_only: bool = False,
) -> list[Account]:
    """Find accounts whose code or name contains ``query``, ignoring letter case.

    Args:
        session: Open session. Only reads are performed.
        query: Text typed by the user. Surrounding spaces are removed. ``%`` and
            ``_`` match only themselves. An empty query returns the recently
            used accounts instead.
        limit: Maximum number of results. Values above 20 are reduced to 20.
        cash_only: When true, return only accounts with ``is_cash`` set
            (Requirement 13.3).

    Returns:
        Matching accounts. An account whose code equals ``query`` exactly comes
        first. The remaining matches are ordered by code.

    Raises:
        DomainError: ``invalid_search_limit`` when ``limit`` is below 1.
    """
    _check_limit(limit)
    text = query.strip()
    if not text:
        return recently_used_accounts(
            session, limit=min(limit, RECENT_LIMIT), cash_only=cash_only
        )

    limit = min(limit, SEARCH_LIMIT_MAX)
    lowered = text.lower()
    matches = (
        Account.code.icontains(text, autoescape=True)
        | Account.name.icontains(text, autoescape=True)
    )
    stmt = select(Account).where(matches)
    if cash_only:
        stmt = stmt.where(Account.is_cash.is_(True))
    # Exact code first (0 sorts before 1), then code and id for a stable order.
    exact_first = case((func.lower(Account.code) == lowered, 0), else_=1)
    stmt = stmt.order_by(exact_first, Account.code, Account.id).limit(limit)
    return list(session.scalars(stmt))


def recently_used_accounts(
    session: Session,
    limit: int = RECENT_LIMIT,
    cash_only: bool = False,
) -> list[Account]:
    """Return accounts ordered by the latest ``posting_date`` of their journal lines.

    Ties on posting date go to the account whose most recent line was written
    last. Accounts with no journal lines are not returned.

    Args:
        session: Open session. Only reads are performed.
        limit: Maximum number of accounts. Defaults to 10.
        cash_only: When true, return only accounts with ``is_cash`` set.

    Raises:
        DomainError: ``invalid_search_limit`` when ``limit`` is below 1.
    """
    _check_limit(limit)
    last_used = func.max(JournalEntry.posting_date)
    last_line = func.max(JournalLine.id)
    stmt = (
        select(Account)
        .join(JournalLine, JournalLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
    )
    if cash_only:
        stmt = stmt.where(Account.is_cash.is_(True))
    stmt = (
        stmt.group_by(Account.id)
        .order_by(last_used.desc(), last_line.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt))


def _check_limit(limit: int) -> None:
    if limit < 1:
        raise DomainError(
            "invalid_search_limit",
            "Search limit must be at least 1.",
            {"limit": limit},
        )
