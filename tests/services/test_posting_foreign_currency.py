"""Foreign currency conversion during posting (Requirements 7.2, 7.6, 7.7).

Uses an in-memory SQLite database with the real ORM schema. The connection
setup matches test_inline_accounts.py: SQLite savepoints work as in PostgreSQL,
and ``btrim`` is provided for the journal_line check constraint.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from fynsys_py.domain.currency import MissingRateError, to_foreign_amount
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput
from fynsys_py.repositories.models import Account, Base, JournalEntry, JournalLine
from fynsys_py.services.currency import save_exchange_rate
from fynsys_py.services.posting import _check_foreign_fields, post_journal_entry

POSTING_DATE = date(2026, 3, 1)


@pytest.fixture
def session():
    engine = create_engine("sqlite://", poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _disable_pysqlite_begin(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        dbapi_connection.create_function(
            "btrim", 1, lambda value: value.strip(" ") if value is not None else None
        )

    @event.listens_for(engine, "begin")
    def _emit_begin(connection):
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all(
            [
                Account(code="1101", name="Kas", account_type="asset", classification="current"),
                Account(
                    code="1201",
                    name="Tabungan USD",
                    account_type="asset",
                    classification="current",
                    currency="USD",
                ),
                Account(code="4101", name="Gaji", account_type="revenue"),
            ]
        )
        s.commit()
        yield s
    engine.dispose()


def _line(session: Session, entry: JournalEntry, code: str) -> JournalLine:
    return session.scalar(
        select(JournalLine)
        .join(Account, Account.id == JournalLine.account_id)
        .where(JournalLine.entry_id == entry.id, Account.code == code)
    )


def _counts(session: Session) -> tuple[int, int]:
    entries = session.scalar(select(func.count()).select_from(JournalEntry))
    lines = session.scalar(select(func.count()).select_from(JournalLine))
    return entries, lines


def test_debit_on_foreign_account_stores_positive_foreign_amount_and_rate(session):
    save_exchange_rate(session, "USD", Decimal("15000"), POSTING_DATE)
    lines = [
        LineInput(account_code="1201", side="debit", amount=Decimal("1500000.00")),
        LineInput(account_code="4101", side="credit", amount=Decimal("1500000.00")),
    ]

    entry = post_journal_entry(session, POSTING_DATE, "Tabungan", lines)

    usd_line = _line(session, entry, "1201")
    assert usd_line.foreign_amount == Decimal("100.000000")
    assert usd_line.exchange_rate == Decimal("15000.000000")
    assert usd_line.debit == Decimal("1500000.00")


def test_credit_on_foreign_account_stores_negative_foreign_amount(session):
    save_exchange_rate(session, "USD", Decimal("15000"), POSTING_DATE)
    lines = [
        LineInput(account_code="1101", side="debit", amount=Decimal("1500000.00")),
        LineInput(account_code="1201", side="credit", amount=Decimal("1500000.00")),
    ]

    entry = post_journal_entry(session, POSTING_DATE, "Tarik USD", lines)

    usd_line = _line(session, entry, "1201")
    assert usd_line.foreign_amount == Decimal("-100.000000")
    assert usd_line.exchange_rate == Decimal("15000.000000")


def test_foreign_amount_is_rounded_to_six_decimals_half_up(session):
    save_exchange_rate(session, "USD", Decimal("3"), POSTING_DATE)
    lines = [
        LineInput(account_code="1201", side="debit", amount=Decimal("100.00")),
        LineInput(account_code="4101", side="credit", amount=Decimal("100.00")),
    ]

    entry = post_journal_entry(session, POSTING_DATE, "Rounding", lines)

    usd_line = _line(session, entry, "1201")
    assert usd_line.foreign_amount == Decimal("33.333333")
    assert usd_line.foreign_amount == to_foreign_amount(Decimal("100.00"), Decimal("3"))


def test_rate_of_the_posting_date_is_used(session):
    save_exchange_rate(session, "USD", Decimal("15000"), date(2026, 3, 1))
    save_exchange_rate(session, "USD", Decimal("16000"), date(2026, 3, 2))
    lines = [
        LineInput(account_code="1201", side="debit", amount=Decimal("1500000.00")),
        LineInput(account_code="4101", side="credit", amount=Decimal("1500000.00")),
    ]

    entry = post_journal_entry(session, date(2026, 3, 2), "Kurs 2 Maret", lines)

    usd_line = _line(session, entry, "1201")
    assert usd_line.exchange_rate == Decimal("16000.000000")
    assert usd_line.foreign_amount == Decimal("93.750000")


def test_missing_rate_rejects_whole_entry_and_writes_nothing(session):
    lines = [
        LineInput(account_code="1201", side="debit", amount=Decimal("1500000.00")),
        LineInput(account_code="1101", side="credit", amount=Decimal("1500000.00")),
    ]
    entries_before, lines_before = _counts(session)

    with pytest.raises(MissingRateError) as excinfo:
        post_journal_entry(session, POSTING_DATE, "Tanpa kurs", lines)

    assert excinfo.value.code == "exchange_rate_missing"
    assert excinfo.value.details == {"currency": "USD", "rate_date": "2026-03-01"}
    assert _counts(session) == (entries_before, lines_before)


def test_rate_on_another_date_does_not_satisfy_the_posting_date(session):
    save_exchange_rate(session, "USD", Decimal("15000"), date(2026, 2, 28))
    lines = [
        LineInput(account_code="1201", side="debit", amount=Decimal("100.00")),
        LineInput(account_code="4101", side="credit", amount=Decimal("100.00")),
    ]

    with pytest.raises(MissingRateError):
        post_journal_entry(session, POSTING_DATE, "Kurs lain tanggal", lines)


def test_idr_only_entry_stores_no_foreign_values(session):
    lines = [
        LineInput(account_code="1101", side="debit", amount=Decimal("5000.00")),
        LineInput(account_code="4101", side="credit", amount=Decimal("5000.00")),
    ]

    entry = post_journal_entry(session, POSTING_DATE, "Rupiah", lines)

    for code in ("1101", "4101"):
        stored = _line(session, entry, code)
        assert stored.foreign_amount is None
        assert stored.exchange_rate is None


def test_mixed_entry_converts_only_the_foreign_line(session):
    save_exchange_rate(session, "USD", Decimal("15000"), POSTING_DATE)
    lines = [
        LineInput(account_code="1201", side="debit", amount=Decimal("750000.00")),
        LineInput(account_code="1101", side="debit", amount=Decimal("750000.00")),
        LineInput(account_code="4101", side="credit", amount=Decimal("1500000.00")),
    ]

    entry = post_journal_entry(session, POSTING_DATE, "Campuran", lines)

    assert _line(session, entry, "1201").foreign_amount == Decimal("50.000000")
    assert _line(session, entry, "1101").foreign_amount is None


def test_guard_rejects_foreign_line_without_foreign_values(session):
    usd = session.scalar(select(Account).where(Account.code == "1201"))
    line_without_pair = JournalLine(
        account_id=usd.id, debit=Decimal("100.00"), credit=Decimal("0")
    )

    with pytest.raises(DomainError) as excinfo:
        _check_foreign_fields(usd, line_without_pair)

    assert excinfo.value.code == "foreign_amount_missing"


def test_guard_rejects_idr_line_carrying_foreign_values(session):
    idr = session.scalar(select(Account).where(Account.code == "1101"))
    line_with_pair = JournalLine(
        account_id=idr.id,
        debit=Decimal("100.00"),
        credit=Decimal("0"),
        foreign_amount=Decimal("1.000000"),
        exchange_rate=Decimal("100.000000"),
    )

    with pytest.raises(DomainError) as excinfo:
        _check_foreign_fields(idr, line_with_pair)

    assert excinfo.value.code == "foreign_amount_missing"
