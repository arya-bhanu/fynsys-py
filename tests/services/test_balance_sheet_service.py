"""Tests for get_balance_sheet (Requirements 6.1 to 6.6).

Uses an in-memory SQLite database with the real ORM tables, so the stored
classification snapshots and posting dates are read back through the query.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from fynsys_py.repositories.models import Account, Base, JournalEntry, JournalLine
from fynsys_py.services.balance_sheet import get_balance_sheet

D = Decimal


@pytest.fixture
def session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _register_btrim(dbapi_connection, _record):
        # PostgreSQL btrim(text) trims spaces. The journal_line check constraint uses it.
        dbapi_connection.create_function(
            "btrim", 1, lambda value: None if value is None else value.strip(" ")
        )

    Base.metadata.create_all(
        engine, tables=[Account.__table__, JournalEntry.__table__, JournalLine.__table__]
    )
    with Session(engine) as s:
        s.add_all(
            [
                Account(code="1101", name="Kas", account_type="asset",
                        classification="current", is_cash=True),
                Account(code="1501", name="Indeks AS", account_type="asset",
                        classification="non_current", is_investment=True, currency="USD"),
                Account(code="2101", name="Pinjaman", account_type="liability",
                        classification="current", allow_override=True),
                Account(code="3001", name="Modal", account_type="equity"),
                Account(code="4001", name="Gaji", account_type="revenue"),
                Account(code="5001", name="Makan", account_type="expense"),
            ]
        )
        s.commit()
        yield s
    engine.dispose()


def _account_id(session: Session, code: str) -> int:
    return session.query(Account).filter_by(code=code).one().id


def _post(
    session: Session,
    posting_date: date,
    lines: list[tuple[str, str, str, str | None, str | None]],
) -> None:
    """Post an entry. Each line is (account_code, side, amount, classification, reason)."""
    entry = JournalEntry(posting_date=posting_date, description="test")
    session.add(entry)
    session.flush()
    for code, side, amount, classification, reason in lines:
        session.add(
            JournalLine(
                entry_id=entry.id,
                account_id=_account_id(session, code),
                debit=D(amount) if side == "debit" else D("0"),
                credit=D(amount) if side == "credit" else D("0"),
                classification=classification,
                override_reason=reason,
            )
        )
    session.commit()


def _seed_books(session: Session) -> None:
    # Capital deposit.
    _post(session, date(2026, 1, 1), [
        ("1101", "debit", "100.00", "current", None),
        ("3001", "credit", "100.00", None, None),
    ])
    # Salary received.
    _post(session, date(2026, 1, 5), [
        ("1101", "debit", "50.00", "current", None),
        ("4001", "credit", "50.00", None, None),
    ])
    # Meal paid from cash.
    _post(session, date(2026, 1, 6), [
        ("5001", "debit", "20.00", None, None),
        ("1101", "credit", "20.00", "current", None),
    ])
    # Index purchase on credit. The liability is overridden to non-current.
    _post(session, date(2026, 1, 7), [
        ("1501", "debit", "300.00", "non_current", None),
        ("2101", "credit", "300.00", "non_current", "Pinjaman 3 tahun"),
    ])
    # After the report date, so it must be excluded.
    _post(session, date(2026, 2, 1), [
        ("1101", "debit", "999.00", "current", None),
        ("4001", "credit", "999.00", None, None),
    ])


def test_balance_sheet_groups_and_balances_seeded_books(session):
    _seed_books(session)

    sheet = get_balance_sheet(session, date(2026, 1, 31))

    assert sheet.current_assets == D("130.00")
    assert sheet.non_current_assets == D("300.00")
    assert sheet.total_assets == D("430.00")
    assert sheet.current_liabilities == D("0")
    assert sheet.non_current_liabilities == D("300.00")
    assert sheet.equity_capital == D("100.00")
    assert sheet.period_result == D("30.00")
    assert sheet.total_equity == D("130.00")
    assert sheet.is_balanced is True
    assert sheet.imbalance == D("0")


def test_line_override_decides_the_bucket_not_the_account_default(session):
    _seed_books(session)

    sheet = get_balance_sheet(session, date(2026, 1, 31))

    # Account 2101 defaults to current, but the posted line is non-current.
    assert sheet.current_liabilities == D("0")
    assert sheet.non_current_liabilities == D("300.00")


def test_entries_after_as_of_are_excluded(session):
    _seed_books(session)

    later = get_balance_sheet(session, date(2026, 2, 1))
    earlier = get_balance_sheet(session, date(2026, 1, 31))

    assert later.current_assets == D("1129.00")
    assert later.period_result == D("1029.00")
    assert earlier.current_assets == D("130.00")


def test_unbalanced_stored_books_report_imbalance(session):
    # Inserted directly, bypassing the posting service, to simulate bad data.
    _post(session, date(2026, 1, 2), [
        ("1101", "debit", "75.00", "current", None),
        ("3001", "credit", "70.00", None, None),
    ])

    sheet = get_balance_sheet(session, date(2026, 1, 31))

    assert sheet.is_balanced is False
    assert sheet.imbalance == D("5.00")


def test_empty_books_give_zero_balanced_sheet(session):
    sheet = get_balance_sheet(session, date(2026, 1, 31))

    assert sheet.total_assets == D("0")
    assert sheet.is_balanced is True
