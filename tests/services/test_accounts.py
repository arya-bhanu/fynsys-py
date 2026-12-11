"""Tests for create_account (Requirements 1.1 to 1.4 and 13.1).

Uses an in-memory SQLite database with the real ORM table, so the unique
constraint on account.code is enforced by the database.
"""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Account, Base
from fynsys_py.services.accounts import create_account


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[Account.__table__])
    with Session(engine) as s:
        yield s
    engine.dispose()


def _all_accounts(session: Session) -> list[Account]:
    return list(session.scalars(select(Account).order_by(Account.code)))


def test_asset_with_classification_is_stored(session):
    row = create_account(session, "1101", "Bank BCA", "asset", "current", is_cash=True)

    stored = _all_accounts(session)
    assert len(stored) == 1
    assert stored[0].id == row.id
    assert stored[0].code == "1101"
    assert stored[0].name == "Bank BCA"
    assert stored[0].account_type == "asset"
    assert stored[0].classification == "current"
    assert stored[0].is_cash is True
    assert stored[0].currency == "IDR"


def test_liability_requires_classification(session):
    with pytest.raises(DomainError) as exc:
        create_account(session, "2101", "Utang Kartu", "liability")

    assert exc.value.code == "classification_required"
    assert _all_accounts(session) == []


def test_equity_with_classification_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        create_account(session, "3001", "Modal", "equity", "current")

    assert exc.value.code == "classification_not_allowed"
    assert _all_accounts(session) == []


def test_expense_without_classification_is_stored(session):
    create_account(session, "5103", "Makan", "expense")

    stored = _all_accounts(session)
    assert stored[0].account_type == "expense"
    assert stored[0].classification is None


def test_surrounding_spaces_are_trimmed(session):
    create_account(session, "  4001 ", "  Gaji  ", "revenue")

    stored = _all_accounts(session)
    assert stored[0].code == "4001"
    assert stored[0].name == "Gaji"


def test_duplicate_code_is_rejected_and_existing_account_unchanged(session):
    create_account(session, "5103", "Makan", "expense")

    with pytest.raises(DomainError) as exc:
        create_account(session, "5103", "Transport", "expense")

    assert exc.value.code == "account_code_exists"
    assert exc.value.details["existing_name"] == "Makan"
    stored = _all_accounts(session)
    assert len(stored) == 1
    assert stored[0].name == "Makan"


def test_new_account_is_usable_after_a_rejected_duplicate(session):
    create_account(session, "5103", "Makan", "expense")
    with pytest.raises(DomainError):
        create_account(session, "5103", "Duplikat", "expense")

    create_account(session, "5104", "Minum", "expense")

    assert [a.code for a in _all_accounts(session)] == ["5103", "5104"]


def test_cash_flag_on_liability_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        create_account(session, "2101", "Utang", "liability", "current", is_cash=True)

    assert exc.value.code == "flag_requires_asset"
    assert _all_accounts(session) == []


def test_investment_account_stores_usd_currency(session):
    create_account(
        session,
        "1501",
        "Index Fund",
        "asset",
        "non_current",
        currency="usd",
        is_investment=True,
    )

    stored = _all_accounts(session)[0]
    assert stored.currency == "USD"
    assert stored.is_investment is True


@pytest.mark.parametrize("currency", ["US", "US1", "   "])
def test_invalid_currency_is_rejected(session, currency):
    with pytest.raises(DomainError) as exc:
        create_account(session, "1502", "Tabungan", "asset", "current", currency=currency)

    assert exc.value.code == "invalid_currency"
    assert _all_accounts(session) == []


def test_blank_code_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        create_account(session, "   ", "Makan", "expense")

    assert exc.value.code == "account_code_required"


def test_blank_name_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        create_account(session, "5103", "  ", "expense")

    assert exc.value.code == "account_name_required"
    assert _all_accounts(session) == []


def test_unknown_account_type_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        create_account(session, "9001", "Lain", "other")

    assert exc.value.code == "invalid_account_type"


def test_unknown_classification_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        create_account(session, "1101", "Bank", "asset", "long_term")

    assert exc.value.code == "invalid_classification"
    assert _all_accounts(session) == []
