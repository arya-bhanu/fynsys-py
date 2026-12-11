"""Tests for record_investment_purchase and lot storage (Requirements 9.1, 9.2, 9.3, 9.7).

Uses an in-memory SQLite database with the real ORM tables. The connection setup
matches the other service tests: savepoints behave as in PostgreSQL, and ``btrim``
is provided for the journal_line check constraint.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.investments import InvestmentPurchase
from fynsys_py.repositories.models import (
    Account,
    Base,
    InvestmentLot,
    JournalEntry,
    JournalLine,
)
from fynsys_py.services.currency import save_exchange_rate
from fynsys_py.services.investments import record_investment_purchase
from fynsys_py.services.unit_price import save_unit_price

PURCHASE_DATE = date(2026, 3, 10)


@pytest.fixture
def session() -> Iterator[Session]:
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
                Account(
                    code="1101", name="Kas", account_type="asset",
                    classification="current", is_cash=True,
                ),
                Account(
                    code="1301", name="Indeks AS", account_type="asset",
                    classification="non_current", currency="USD", is_investment=True,
                ),
                Account(
                    code="1302", name="Indeks IDR", account_type="asset",
                    classification="non_current", is_investment=True,
                ),
                Account(code="4101", name="Gaji", account_type="revenue"),
                Account(code="5201", name="Biaya Transaksi", account_type="expense"),
                Account(code="5202", name="Biaya Lain", account_type="expense"),
            ]
        )
        s.commit()
        save_unit_price(s, "1301", Decimal("100"), PURCHASE_DATE)
        save_exchange_rate(s, "USD", Decimal("15000"), PURCHASE_DATE)
        yield s
    engine.dispose()


def _purchase(**overrides) -> InvestmentPurchase:
    values = {
        "investment_account_code": "1301",
        "cash_account_code": "1101",
        "fee_expense_account_code": "5201",
        "purchase_date": PURCHASE_DATE,
        "acquisition_cost_idr": Decimal("1000000.00"),
        "transaction_fee_idr": Decimal("0"),
    }
    values.update(overrides)
    return InvestmentPurchase(**values)


def _counts(session: Session) -> tuple[int, int, int]:
    entries = session.scalar(select(func.count()).select_from(JournalEntry))
    lines = session.scalar(select(func.count()).select_from(JournalLine))
    lots = session.scalar(select(func.count()).select_from(InvestmentLot))
    return entries, lines, lots


def _lines_by_code(session: Session, entry_id: int) -> dict[str, JournalLine]:
    rows = session.execute(
        select(JournalLine, Account.code)
        .join(Account, Account.id == JournalLine.account_id)
        .where(JournalLine.entry_id == entry_id)
    ).all()
    return {code: line for line, code in rows}


def test_purchase_stores_lot_with_units_price_rate_and_cost(session):
    lot = record_investment_purchase(session, _purchase())

    assert lot.purchase_date == PURCHASE_DATE
    assert lot.units == Decimal("0.666667")
    assert lot.acquisition_cost == Decimal("1000000.00")
    assert lot.transaction_fee == Decimal("0.00")
    assert lot.purchase_unit_price == Decimal("100.000000")
    assert lot.purchase_rate == Decimal("15000.000000")


def test_purchase_posts_balanced_entry_with_fee_as_expense(session):
    lot = record_investment_purchase(
        session, _purchase(transaction_fee_idr=Decimal("15000.00"))
    )

    entry = session.get(JournalEntry, lot.journal_entry_id)
    lines = _lines_by_code(session, entry.id)
    assert lines["1301"].debit == Decimal("1000000.00")
    assert lines["1301"].foreign_amount == Decimal("66.666667")
    assert lines["5201"].debit == Decimal("15000.00")
    assert lines["1101"].credit == Decimal("1015000.00")

    total_debit = sum(line.debit for line in lines.values())
    total_credit = sum(line.credit for line in lines.values())
    assert total_debit == total_credit == Decimal("1015000.00")


def test_zero_fee_posts_no_fee_line(session):
    lot = record_investment_purchase(session, _purchase())

    lines = _lines_by_code(session, lot.journal_entry_id)
    assert set(lines) == {"1301", "1101"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"acquisition_cost_idr": Decimal("0")},
        {"acquisition_cost_idr": Decimal("-1.00")},
        {"transaction_fee_idr": Decimal("-0.01")},
    ],
)
def test_invalid_amounts_are_rejected_and_write_nothing(session, overrides):
    before = _counts(session)

    with pytest.raises(DomainError) as excinfo:
        record_investment_purchase(session, _purchase(**overrides))

    assert excinfo.value.code == "invalid_purchase_amount"
    assert _counts(session) == before


def test_missing_unit_price_rejects_purchase(session):
    before = _counts(session)

    with pytest.raises(DomainError) as excinfo:
        record_investment_purchase(session, _purchase(purchase_date=date(2026, 3, 11)))

    assert excinfo.value.code == "price_or_rate_missing"
    assert excinfo.value.details["missing"] == ["unit_price"]
    assert _counts(session) == before


def test_missing_exchange_rate_rejects_purchase(session):
    save_unit_price(session, "1301", Decimal("101"), date(2026, 3, 11))
    before = _counts(session)

    with pytest.raises(DomainError) as excinfo:
        record_investment_purchase(session, _purchase(purchase_date=date(2026, 3, 11)))

    assert excinfo.value.code == "price_or_rate_missing"
    assert excinfo.value.details["missing"] == ["exchange_rate"]
    assert _counts(session) == before


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"investment_account_code": "1302"}, "investment_requires_foreign_currency"),
        ({"investment_account_code": "4101"}, "not_investment_account"),
        ({"cash_account_code": "5202"}, "cash_account_not_asset"),
        ({"fee_expense_account_code": "4101"}, "fee_account_not_expense"),
    ],
)
def test_account_roles_are_checked_before_writing(session, overrides, code):
    before = _counts(session)

    with pytest.raises(DomainError) as excinfo:
        record_investment_purchase(session, _purchase(**overrides))

    assert excinfo.value.code == code
    assert _counts(session) == before
