"""Tests for save_unit_price (Requirements 9.4 and 9.5).

Uses an in-memory SQLite database with the real ORM tables, so the unique
constraint on (account_id, price_date) is enforced by the database.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Account, Base, UnitPrice
from fynsys_py.services.unit_price import save_unit_price


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine, tables=[Account.__table__, UnitPrice.__table__]
    )
    with Session(engine) as s:
        s.add_all(
            [
                Account(
                    code="1501",
                    name="Index Fund",
                    account_type="asset",
                    classification="non_current",
                    is_investment=True,
                    currency="USD",
                ),
                Account(
                    code="1101",
                    name="Bank",
                    account_type="asset",
                    classification="current",
                    is_cash=True,
                ),
                Account(code="3001", name="Capital", account_type="equity"),
            ]
        )
        s.commit()
        yield s
    engine.dispose()


def _stored_prices(session: Session) -> list[UnitPrice]:
    return list(session.scalars(select(UnitPrice).order_by(UnitPrice.price_date)))


def test_missing_price_date_uses_system_date(session):
    row = save_unit_price(session, "1501", Decimal("120.000000"))

    assert row.price_date == date.today()
    assert row.unit_price == Decimal("120.000000")


def test_explicit_price_date_is_stored(session):
    row = save_unit_price(session, "1501", Decimal("118.500000"), date(2026, 1, 15))

    stored = _stored_prices(session)
    assert len(stored) == 1
    assert stored[0].id == row.id
    assert stored[0].price_date == date(2026, 1, 15)
    assert stored[0].unit_price == Decimal("118.500000")


def test_duplicate_date_is_rejected_and_existing_price_kept(session):
    save_unit_price(session, "1501", Decimal("118.500000"), date(2026, 1, 15))

    with pytest.raises(DomainError) as exc:
        save_unit_price(session, "1501", Decimal("999.000000"), date(2026, 1, 15))

    assert exc.value.code == "unit_price_exists"
    assert exc.value.details["existing_unit_price"] == "118.500000"
    stored = _stored_prices(session)
    assert len(stored) == 1
    assert stored[0].unit_price == Decimal("118.500000")


def test_duplicate_default_date_is_rejected(session):
    save_unit_price(session, "1501", Decimal("120.000000"))

    with pytest.raises(DomainError) as exc:
        save_unit_price(session, "1501", Decimal("121.000000"))

    assert exc.value.code == "unit_price_exists"
    assert _stored_prices(session)[0].unit_price == Decimal("120.000000")


def test_same_date_on_different_account_is_allowed(session):
    other = Account(
        code="1502",
        name="Second Index Fund",
        account_type="asset",
        classification="non_current",
        is_investment=True,
        currency="USD",
    )
    session.add(other)
    session.commit()

    save_unit_price(session, "1501", Decimal("120.000000"), date(2026, 2, 1))
    save_unit_price(session, "1502", Decimal("50.000000"), date(2026, 2, 1))

    assert len(_stored_prices(session)) == 2


def test_same_account_on_different_dates_is_allowed(session):
    save_unit_price(session, "1501", Decimal("120.000000"), date(2026, 2, 1))
    save_unit_price(session, "1501", Decimal("121.000000"), date(2026, 2, 2))

    assert len(_stored_prices(session)) == 2


def test_unknown_account_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        save_unit_price(session, "9999", Decimal("120.000000"))

    assert exc.value.code == "account_not_found"
    assert _stored_prices(session) == []


def test_non_investment_account_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        save_unit_price(session, "1101", Decimal("120.000000"))

    assert exc.value.code == "not_investment_account"
    assert _stored_prices(session) == []


@pytest.mark.parametrize("price", [Decimal("0"), Decimal("-1.000000")])
def test_non_positive_price_is_rejected(session, price):
    with pytest.raises(DomainError) as exc:
        save_unit_price(session, "1501", price, date(2026, 2, 1))

    assert exc.value.code == "unit_price_must_be_positive"
    assert _stored_prices(session) == []
