"""Storage and lookup tests for exchange rates (Requirements 7.3-7.5, 7.7).

Uses an in-memory SQLite database with the real ORM table, so the unique
constraint on (currency, rate_date) is enforced by the database.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from fynsys_py.domain.currency import DuplicateExchangeRateError, MissingRateError
from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Base, ExchangeRate
from fynsys_py.services.currency import get_exchange_rate, save_exchange_rate


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[ExchangeRate.__table__])
    with Session(engine) as s:
        yield s
    engine.dispose()


def test_saved_rate_is_returned_for_its_date(session: Session) -> None:
    save_exchange_rate(session, "USD", Decimal("15250.500000"), date(2026, 12, 11))

    assert get_exchange_rate(session, "USD", date(2026, 12, 11)) == Decimal("15250.500000")


def test_rate_date_defaults_to_system_date(session: Session) -> None:
    rate = save_exchange_rate(session, "USD", Decimal("15000"))

    assert rate.rate_date == date.today()
    assert get_exchange_rate(session, "USD", date.today()) == Decimal("15000")


def test_duplicate_currency_and_date_is_rejected_and_existing_rate_kept(
    session: Session,
) -> None:
    day = date(2026, 12, 11)
    save_exchange_rate(session, "USD", Decimal("15000"), day)

    with pytest.raises(DuplicateExchangeRateError) as excinfo:
        save_exchange_rate(session, "USD", Decimal("16000"), day)

    assert excinfo.value.code == "exchange_rate_exists"
    assert excinfo.value.details == {"currency": "USD", "rate_date": "2026-12-11"}
    assert get_exchange_rate(session, "USD", day) == Decimal("15000")
    stored_count = session.scalar(
        select(func.count()).select_from(ExchangeRate).where(
            ExchangeRate.currency == "USD", ExchangeRate.rate_date == day
        )
    )
    assert stored_count == 1


def test_same_currency_on_another_date_is_allowed(session: Session) -> None:
    save_exchange_rate(session, "USD", Decimal("15000"), date(2026, 12, 11))
    save_exchange_rate(session, "USD", Decimal("15100"), date(2026, 12, 12))

    assert get_exchange_rate(session, "USD", date(2026, 12, 12)) == Decimal("15100")


def test_missing_rate_raises_missing_rate_error(session: Session) -> None:
    with pytest.raises(MissingRateError) as excinfo:
        get_exchange_rate(session, "USD", date(2000, 1, 1))

    assert excinfo.value.code == "exchange_rate_missing"


@pytest.mark.parametrize("rate", [Decimal("0"), Decimal("-1.000000")])
def test_non_positive_rate_is_rejected(session: Session, rate: Decimal) -> None:
    with pytest.raises(DomainError) as excinfo:
        save_exchange_rate(session, "USD", rate, date(2026, 12, 13))

    assert excinfo.value.code == "amount_must_be_positive"
    with pytest.raises(MissingRateError):
        get_exchange_rate(session, "USD", date(2026, 12, 13))
