"""Tests for post_investment_valuation (Requirements 9.9 and 9.10).

Uses an in-memory SQLite database with the real ORM tables.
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
from fynsys_py.repositories.models import Account, Base, JournalEntry, JournalLine
from fynsys_py.services.currency import save_exchange_rate
from fynsys_py.services.investment_valuation_posting import post_investment_valuation
from fynsys_py.services.investments import record_investment_purchase
from fynsys_py.services.unit_price import save_unit_price

PURCHASE = date(2026, 3, 10)
UP_DATE = date(2026, 6, 30)
DOWN_DATE = date(2026, 9, 30)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://", poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection, _record):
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
                Account(code="4201", name="Untung Investasi", account_type="revenue"),
                Account(code="5201", name="Biaya Transaksi", account_type="expense"),
                Account(code="4301", name="Untung USD", account_type="revenue", currency="USD"),
                Account(
                    code="2101", name="Utang", account_type="liability",
                    classification="current",
                ),
            ]
        )
        s.commit()

        save_unit_price(s, "1301", Decimal("100"), PURCHASE)
        save_exchange_rate(s, "USD", Decimal("15000"), PURCHASE)
        save_unit_price(s, "1301", Decimal("120"), UP_DATE)
        save_exchange_rate(s, "USD", Decimal("16000"), UP_DATE)
        save_unit_price(s, "1301", Decimal("90"), DOWN_DATE)
        save_exchange_rate(s, "USD", Decimal("15000"), DOWN_DATE)

        # One unit bought for 1,500,000 IDR.
        record_investment_purchase(
            s,
            InvestmentPurchase(
                investment_account_code="1301",
                cash_account_code="1101",
                fee_expense_account_code="5201",
                purchase_date=PURCHASE,
                acquisition_cost_idr=Decimal("1500000.00"),
                transaction_fee_idr=Decimal("0"),
            ),
        )
        yield s
    engine.dispose()


def _entry_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(JournalEntry))


def _lines(session: Session, entry: JournalEntry) -> dict[str, JournalLine]:
    rows = session.execute(
        select(Account.code, JournalLine)
        .join(JournalLine, JournalLine.account_id == Account.id)
        .where(JournalLine.entry_id == entry.id)
    ).all()
    return {code: line for code, line in rows}


def test_gain_debits_investment_and_credits_gain_account(session):
    entry = post_investment_valuation(session, "1301", UP_DATE, "4201")

    assert entry is not None
    assert entry.posting_date == UP_DATE
    lines = _lines(session, entry)
    assert lines["1301"].debit == Decimal("420000.00")
    assert lines["1301"].credit == Decimal("0")
    assert lines["4201"].credit == Decimal("420000.00")
    assert lines["1301"].foreign_amount == Decimal("0")


def test_loss_credits_investment_and_debits_gain_account(session):
    post_investment_valuation(session, "1301", UP_DATE, "4201")
    entry = post_investment_valuation(session, "1301", DOWN_DATE, "4201")

    # Market value 1,350,000 against book value 1,920,000.
    assert entry is not None
    lines = _lines(session, entry)
    assert lines["1301"].credit == Decimal("570000.00")
    assert lines["4201"].debit == Decimal("570000.00")


def test_posting_twice_for_unchanged_value_posts_nothing_second_time(session):
    first = post_investment_valuation(session, "1301", UP_DATE, "4201")
    count_after_first = _entry_count(session)

    second = post_investment_valuation(session, "1301", UP_DATE, "4201")

    assert first is not None
    assert second is None
    assert _entry_count(session) == count_after_first


def test_no_entry_when_book_value_already_equals_market_value(session):
    # At the purchase date the book value equals the market value.
    assert post_investment_valuation(session, "1301", PURCHASE, "4201") is None


def test_missing_price_or_rate_posts_nothing(session):
    before = _entry_count(session)
    with pytest.raises(DomainError) as exc:
        post_investment_valuation(session, "1301", date(2026, 7, 1), "4201")
    assert exc.value.code == "price_or_rate_missing"
    assert _entry_count(session) == before


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("9999", "account_not_found"),
        ("2101", "gain_loss_account_type_invalid"),
        ("4301", "gain_loss_account_must_be_base_currency"),
    ],
)
def test_invalid_gain_loss_account_is_rejected(session, code, expected):
    before = _entry_count(session)
    with pytest.raises(DomainError) as exc:
        post_investment_valuation(session, "1301", UP_DATE, code)
    assert exc.value.code == expected
    assert _entry_count(session) == before


def test_non_investment_account_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        post_investment_valuation(session, "1101", UP_DATE, "4201")
    assert exc.value.code == "not_investment_account"
