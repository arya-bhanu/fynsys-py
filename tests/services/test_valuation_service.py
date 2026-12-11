"""Tests for valuate_investment (Requirements 9.6, 9.7, and 9.8).

Uses an in-memory SQLite database with the real ORM tables. The connection setup
matches the purchase service tests: ``btrim`` is provided for the journal_line
check constraint, and transactions are started explicitly.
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
from fynsys_py.services.valuation import valuate_investment

FIRST_PURCHASE = date(2026, 3, 10)
SECOND_PURCHASE = date(2026, 4, 1)
VALUATION_DATE = date(2026, 6, 30)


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
            ]
        )
        s.commit()

        save_unit_price(s, "1301", Decimal("100"), FIRST_PURCHASE)
        save_exchange_rate(s, "USD", Decimal("15000"), FIRST_PURCHASE)
        save_unit_price(s, "1301", Decimal("110"), SECOND_PURCHASE)
        save_exchange_rate(s, "USD", Decimal("15500"), SECOND_PURCHASE)
        save_unit_price(s, "1301", Decimal("120"), VALUATION_DATE)
        save_exchange_rate(s, "USD", Decimal("16000"), VALUATION_DATE)

        # Each purchase buys exactly one unit, so the expected values stay simple.
        record_investment_purchase(
            s,
            InvestmentPurchase(
                investment_account_code="1301",
                cash_account_code="1101",
                fee_expense_account_code="5201",
                purchase_date=FIRST_PURCHASE,
                acquisition_cost_idr=Decimal("1500000.00"),
                transaction_fee_idr=Decimal("0"),
            ),
        )
        record_investment_purchase(
            s,
            InvestmentPurchase(
                investment_account_code="1301",
                cash_account_code="1101",
                fee_expense_account_code="5201",
                purchase_date=SECOND_PURCHASE,
                acquisition_cost_idr=Decimal("1705000.00"),
                transaction_fee_idr=Decimal("0"),
            ),
        )
        yield s
    engine.dispose()


def _counts(session: Session) -> tuple[int, int, int]:
    entries = session.scalar(select(func.count()).select_from(JournalEntry))
    lines = session.scalar(select(func.count()).select_from(JournalLine))
    lots = session.scalar(select(func.count()).select_from(InvestmentLot))
    return entries, lines, lots


def test_each_lot_is_valued_with_price_and_currency_split(session):
    valuations = valuate_investment(session, "1301", VALUATION_DATE)

    assert len(valuations) == 2
    first, second = valuations

    assert first.market_value_idr == Decimal("1920000.00")
    assert first.acquisition_cost_idr == Decimal("1500000.00")
    assert first.unrealized_gain_idr == Decimal("420000.00")
    assert first.price_effect_idr == Decimal("320000.00")
    assert first.currency_effect_idr == Decimal("100000.00")

    # Purchase at 110 and 15500: price effect 1 x 10 x 16000, currency effect 110 x 500.
    assert second.market_value_idr == Decimal("1920000.00")
    assert second.acquisition_cost_idr == Decimal("1705000.00")
    assert second.unrealized_gain_idr == Decimal("215000.00")
    assert second.price_effect_idr == Decimal("160000.00")
    assert second.currency_effect_idr == Decimal("55000.00")


def test_results_are_ordered_by_lot_id_and_price_plus_currency_equals_gain(session):
    valuations = valuate_investment(session, "1301", VALUATION_DATE)

    lot_ids = session.scalars(select(InvestmentLot.id).order_by(InvestmentLot.id)).all()
    assert [v.lot_id for v in valuations] == lot_ids
    for v in valuations:
        assert v.price_effect_idr + v.currency_effect_idr == v.unrealized_gain_idr


def test_lots_bought_after_valuation_date_are_excluded(session):
    save_unit_price(session, "1301", Decimal("100"), date(2026, 3, 31))
    save_exchange_rate(session, "USD", Decimal("15000"), date(2026, 3, 31))

    valuations = valuate_investment(session, "1301", date(2026, 3, 31))

    assert len(valuations) == 1
    assert valuations[0].market_value_idr == Decimal("1500000.00")


def test_missing_unit_price_is_rejected(session):
    save_exchange_rate(session, "USD", Decimal("16000"), date(2026, 7, 1))

    with pytest.raises(DomainError) as exc:
        valuate_investment(session, "1301", date(2026, 7, 1))

    assert exc.value.code == "price_or_rate_missing"
    assert exc.value.details["missing"] == ["unit_price"]


def test_missing_exchange_rate_is_rejected(session):
    save_unit_price(session, "1301", Decimal("120"), date(2026, 7, 2))

    with pytest.raises(DomainError) as exc:
        valuate_investment(session, "1301", date(2026, 7, 2))

    assert exc.value.code == "price_or_rate_missing"
    assert exc.value.details["missing"] == ["exchange_rate"]


def test_both_missing_values_are_reported_together(session):
    with pytest.raises(DomainError) as exc:
        valuate_investment(session, "1301", date(2026, 7, 3))

    assert exc.value.code == "price_or_rate_missing"
    assert exc.value.details["missing"] == ["unit_price", "exchange_rate"]


def test_non_investment_account_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        valuate_investment(session, "4101", VALUATION_DATE)

    assert exc.value.code == "not_investment_account"


def test_unknown_account_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        valuate_investment(session, "9999", VALUATION_DATE)

    assert exc.value.code == "account_not_found"


def test_valuation_writes_nothing(session):
    before = _counts(session)

    valuate_investment(session, "1301", VALUATION_DATE)

    assert _counts(session) == before
