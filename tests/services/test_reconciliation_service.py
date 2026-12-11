"""Database-backed tests for book balance and reconciliation recalculation.

Uses an in-memory SQLite database with the real ORM tables (Requirements 4.1-4.4).
SQLite has no ``btrim``, which the ``journal_line`` check constraint uses, so the
test connection registers an equivalent function.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import (
    Account,
    Base,
    JournalEntry,
    JournalLine,
    Reconciliation,
)
from fynsys_py.services.reconciliation import get_book_balance, recalculate_reconciliation

TABLES = [
    Account.__table__,
    JournalEntry.__table__,
    JournalLine.__table__,
    Reconciliation.__table__,
]


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _register_btrim(dbapi_connection, _record) -> None:  # type: ignore[no-untyped-def]
        dbapi_connection.create_function("btrim", 1, lambda s: s.strip() if s is not None else None)

    Base.metadata.create_all(engine, tables=TABLES)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as s:
        yield s


def make_account(session: Session, code: str, account_type: str = "asset") -> Account:
    classification = "current" if account_type in ("asset", "liability") else None
    account = Account(
        code=code,
        name=f"Account {code}",
        account_type=account_type,
        classification=classification,
    )
    session.add(account)
    session.flush()
    return account


def post(
    session: Session,
    posted: date,
    lines: list[tuple[Account, str, str]],
) -> None:
    """Post one entry. Each tuple is (account, debit, credit)."""
    entry = JournalEntry(posting_date=posted, description="test entry")
    session.add(entry)
    session.flush()
    for account, debit, credit in lines:
        session.add(
            JournalLine(
                entry_id=entry.id,
                account_id=account.id,
                debit=Decimal(debit),
                credit=Decimal(credit),
            )
        )
    session.flush()


def test_book_balance_sums_debits_minus_credits_across_entries(session: Session) -> None:
    bank = make_account(session, "1000")
    income = make_account(session, "4000", "revenue")
    post(session, date(2026, 1, 5), [(bank, "1000.00", "0"), (income, "0", "1000.00")])
    post(session, date(2026, 1, 9), [(bank, "0", "250.50"), (income, "250.50", "0")])

    assert get_book_balance(session, bank.id, date(2026, 1, 31)) == Decimal("749.50")


def test_book_balance_respects_the_as_of_date(session: Session) -> None:
    bank = make_account(session, "1000")
    income = make_account(session, "4000", "revenue")
    post(session, date(2026, 1, 5), [(bank, "1000.00", "0"), (income, "0", "1000.00")])
    post(session, date(2026, 2, 1), [(bank, "400.00", "0"), (income, "0", "400.00")])

    assert get_book_balance(session, bank.id, date(2026, 1, 31)) == Decimal("1000.00")
    assert get_book_balance(session, bank.id, date(2026, 2, 1)) == Decimal("1400.00")


def test_book_balance_ignores_lines_of_other_accounts(session: Session) -> None:
    bank = make_account(session, "1000")
    wallet = make_account(session, "1010")
    income = make_account(session, "4000", "revenue")
    post(session, date(2026, 1, 5), [(bank, "300.00", "0"), (income, "0", "300.00")])
    post(session, date(2026, 1, 5), [(wallet, "700.00", "0"), (income, "0", "700.00")])

    assert get_book_balance(session, bank.id, date(2026, 1, 5)) == Decimal("300.00")


def test_book_balance_of_account_without_lines_is_zero(session: Session) -> None:
    bank = make_account(session, "1000")

    assert get_book_balance(session, bank.id, date(2026, 1, 5)) == Decimal("0")


def test_book_balance_rejects_non_asset_account(session: Session) -> None:
    loan = make_account(session, "2000", "liability")

    with pytest.raises(DomainError) as excinfo:
        get_book_balance(session, loan.id, date(2026, 1, 5))

    assert excinfo.value.code == "reconciliation_requires_asset"


def test_book_balance_rejects_unknown_account(session: Session) -> None:
    with pytest.raises(DomainError) as excinfo:
        get_book_balance(session, 999, date(2026, 1, 5))

    assert excinfo.value.code == "account_not_found"


def test_recalculate_sets_difference_and_status_when_unreconciled(session: Session) -> None:
    bank = make_account(session, "1000")
    income = make_account(session, "4000", "revenue")
    post(session, date(2026, 1, 5), [(bank, "1000.00", "0"), (income, "0", "1000.00")])
    rec = Reconciliation(
        account_id=bank.id,
        as_of_date=date(2026, 1, 31),
        external_balance=Decimal("1200.00"),
        book_balance=Decimal("0"),
        difference=Decimal("0"),
        status="reconciled",
    )
    session.add(rec)
    session.flush()

    recalculate_reconciliation(session, rec)

    assert rec.book_balance == Decimal("1000.00")
    assert rec.difference == Decimal("200.00")
    assert rec.status == "unreconciled"


def test_recalculate_marks_reconciled_when_balances_match(session: Session) -> None:
    bank = make_account(session, "1000")
    income = make_account(session, "4000", "revenue")
    post(session, date(2026, 1, 5), [(bank, "1000.00", "0"), (income, "0", "1000.00")])
    rec = Reconciliation(
        account_id=bank.id,
        as_of_date=date(2026, 1, 31),
        external_balance=Decimal("1000.00"),
        book_balance=Decimal("0"),
        difference=Decimal("0"),
        status="unreconciled",
    )
    session.add(rec)
    session.flush()

    recalculate_reconciliation(session, rec)

    assert rec.difference == Decimal("0.00")
    assert rec.status == "reconciled"
