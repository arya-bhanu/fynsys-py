from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from fynsys_py.domain.accounts import AccountType, Classification
from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Account, Base, JournalEntry, JournalLine
from fynsys_py.services.period_summary import summarize_period

START = date(2026, 1, 1)
END = date(2026, 1, 31)


@pytest.fixture
def session() -> Iterator[Session]:
    """A fresh in-memory SQLite database for each test."""
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _register_btrim(dbapi_connection, _record):
        # The models' CHECK constraints call PostgreSQL's btrim(). SQLite needs a stand-in.
        dbapi_connection.create_function(
            "btrim", 1, lambda value: None if value is None else value.strip()
        )

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _account(session: Session, code: str, name: str, account_type: AccountType,
             classification: Classification | None = None) -> Account:
    account = Account(
        code=code,
        name=name,
        account_type=account_type.value,
        classification=classification.value if classification else None,
    )
    session.add(account)
    session.flush()
    return account


def _post(session: Session, posting_date: date, sides: list[tuple[Account, str, str]]) -> None:
    """Post one entry. Each side is (account, debit, credit) with string amounts."""
    entry = JournalEntry(posting_date=posting_date, description="test")
    session.add(entry)
    session.flush()
    for account, debit, credit in sides:
        session.add(
            JournalLine(
                entry_id=entry.id,
                account_id=account.id,
                debit=Decimal(debit),
                credit=Decimal(credit),
                classification=None,
            )
        )
    session.flush()


def test_totals_revenue_and_expense_from_posted_lines(session):
    kas = _account(session, "1101", "Kas", AccountType.ASSET, Classification.CURRENT)
    makan = _account(session, "5103", "Makan", AccountType.EXPENSE)
    gaji = _account(session, "4101", "Gaji", AccountType.REVENUE)

    _post(session, date(2026, 1, 5), [(kas, "5000000.00", "0"), (gaji, "0", "5000000.00")])
    _post(session, date(2026, 1, 10), [(makan, "12000.00", "0"), (kas, "0", "12000.00")])

    summary = summarize_period(session, START, END)

    assert summary.revenue_total == Decimal("5000000.00")
    assert summary.expense_total == Decimal("12000.00")
    assert summary.net_result == Decimal("4988000.00")
    assert [a.account_code for a in summary.expense_accounts] == ["5103"]
    assert summary.expense_accounts[0].account_name == "Makan"
    assert summary.total_debit == summary.total_credit == Decimal("5012000.00")


def test_period_bounds_are_inclusive_and_exclude_outside_dates(session):
    kas = _account(session, "1101", "Kas", AccountType.ASSET, Classification.CURRENT)
    makan = _account(session, "5103", "Makan", AccountType.EXPENSE)

    _post(session, date(2025, 12, 31), [(makan, "100.00", "0"), (kas, "0", "100.00")])
    _post(session, START, [(makan, "200.00", "0"), (kas, "0", "200.00")])
    _post(session, END, [(makan, "400.00", "0"), (kas, "0", "400.00")])
    _post(session, date(2026, 2, 1), [(makan, "800.00", "0"), (kas, "0", "800.00")])

    summary = summarize_period(session, START, END)

    assert summary.expense_total == Decimal("600.00")


def test_expense_reversal_within_period_reduces_total(session):
    kas = _account(session, "1101", "Kas", AccountType.ASSET, Classification.CURRENT)
    makan = _account(session, "5103", "Makan", AccountType.EXPENSE)

    _post(session, date(2026, 1, 3), [(makan, "12000.00", "0"), (kas, "0", "12000.00")])
    _post(session, date(2026, 1, 4), [(kas, "12000.00", "0"), (makan, "0", "12000.00")])

    summary = summarize_period(session, START, END)

    assert summary.expense_accounts[0].total == Decimal("0.00")


def test_asset_only_entries_count_toward_totals_but_not_accounts(session):
    kas = _account(session, "1101", "Kas", AccountType.ASSET, Classification.CURRENT)
    bank = _account(session, "1102", "Bank", AccountType.ASSET, Classification.NON_CURRENT)

    _post(session, date(2026, 1, 7), [(bank, "1000.00", "0"), (kas, "0", "1000.00")])

    summary = summarize_period(session, START, END)

    assert summary.revenue_accounts == ()
    assert summary.expense_accounts == ()
    assert summary.total_debit == Decimal("1000.00")
    assert summary.total_credit == Decimal("1000.00")


def test_empty_period_returns_zero_totals(session):
    summary = summarize_period(session, START, END)

    assert summary.total_debit == Decimal("0")
    assert summary.total_credit == Decimal("0")
    assert summary.revenue_total == Decimal("0")
    assert summary.expense_total == Decimal("0")
    assert summary.net_result == Decimal("0")


def test_amounts_are_returned_as_decimal(session):
    kas = _account(session, "1101", "Kas", AccountType.ASSET, Classification.CURRENT)
    makan = _account(session, "5103", "Makan", AccountType.EXPENSE)
    _post(session, date(2026, 1, 2), [(makan, "0.10", "0"), (kas, "0", "0.10")])
    _post(session, date(2026, 1, 3), [(makan, "0.20", "0"), (kas, "0", "0.20")])

    summary = summarize_period(session, START, END)

    assert isinstance(summary.expense_total, Decimal)
    assert summary.expense_total == Decimal("0.30")


def test_start_after_end_is_rejected_before_querying(session):
    with pytest.raises(DomainError) as exc:
        summarize_period(session, END, START)
    assert exc.value.code == "invalid_period"
