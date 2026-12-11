"""Tests for foreign currency revaluation: plan and post (Requirements 8.1-8.5).

Uses an in-memory SQLite database with the real ORM schema. Entries are posted
through ``post_journal_entry``, so foreign amounts come from the stored exchange
rates, as they do in production.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from fynsys_py.domain.currency import MissingRateError
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput
from fynsys_py.repositories.models import Account, Base, JournalEntry, JournalLine
from fynsys_py.services.currency import save_exchange_rate
from fynsys_py.services.posting import post_journal_entry
from fynsys_py.services.revaluation import post_revaluation, revaluation_plan

JAN_5 = date(2026, 1, 5)
JAN_31 = date(2026, 1, 31)
FEB_1 = date(2026, 2, 1)


def _sqlite_btrim(value):  # type: ignore[no-untyped-def]
    return None if value is None else value.strip(" ")


@pytest.fixture
def session() -> Iterator[Session]:
    engine: Engine = create_engine("sqlite://", poolclass=StaticPool)

    # pysqlite must not open transactions implicitly, or savepoint rollbacks
    # would not undo earlier writes. The BEGIN below matches PostgreSQL behavior.
    @event.listens_for(engine, "connect")
    def _configure(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        dbapi_connection.isolation_level = None
        dbapi_connection.create_function("btrim", 1, _sqlite_btrim)

    @event.listens_for(engine, "begin")
    def _emit_begin(connection):  # type: ignore[no-untyped-def]
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()


def _account(
    session: Session,
    code: str,
    name: str,
    account_type: str,
    *,
    currency: str = "IDR",
    is_investment: bool = False,
) -> Account:
    classification = "current" if account_type in ("asset", "liability") else None
    account = Account(
        code=code,
        name=name,
        account_type=account_type,
        classification=classification,
        currency=currency,
        is_investment=is_investment,
    )
    session.add(account)
    session.commit()
    return account


@pytest.fixture
def accounts(session: Session) -> dict[str, Account]:
    """Bank in IDR, a USD savings account, a USD index account, and P&L accounts."""
    return {
        "bank": _account(session, "1101", "Bank IDR", "asset"),
        "usd": _account(session, "1201", "Tabungan USD", "asset", currency="USD"),
        "index": _account(
            session, "1301", "Index USD", "asset", currency="USD", is_investment=True
        ),
        "fx_income": _account(session, "4901", "Selisih Kurs", "revenue"),
        "fx_expense": _account(session, "5901", "Rugi Kurs", "expense"),
        "other_asset": _account(session, "1102", "Kas", "asset"),
    }


def _fund_usd(session: Session, usd_account: Account, bank: Account, idr: str, on: date) -> None:
    """Move IDR from the bank into the USD account at that day's rate."""
    post_journal_entry(
        session,
        on,
        "Transfer to USD savings",
        [
            LineInput(account_code=usd_account.code, side="debit", amount=Decimal(idr)),
            LineInput(account_code=bank.code, side="credit", amount=Decimal(idr)),
        ],
    )


def _entry_count(session: Session) -> int:
    return session.scalar(select(func.count(JournalEntry.id))) or 0


def test_plan_computes_target_and_difference_from_current_rate(
    session: Session, accounts: dict[str, Account]
) -> None:
    # 1,500,000 IDR at 15,000 buys 100 USD. At 16,000 the same 100 USD is 1,600,000 IDR.
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_5)
    save_exchange_rate(session, "USD", Decimal("16000"), JAN_31)
    _fund_usd(session, accounts["usd"], accounts["bank"], "1500000.00", JAN_5)

    plan = revaluation_plan(session, JAN_31)

    assert len(plan) == 1
    line = plan[0]
    assert line.account_code == "1201"
    assert line.currency == "USD"
    assert line.foreign_balance == Decimal("100.000000")
    assert line.book_idr == Decimal("1500000.00")
    assert line.target_idr == Decimal("1600000.00")
    assert line.difference == Decimal("100000.00")


def test_plan_excludes_investment_accounts(
    session: Session, accounts: dict[str, Account]
) -> None:
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_5)
    save_exchange_rate(session, "USD", Decimal("16000"), JAN_31)
    _fund_usd(session, accounts["index"], accounts["bank"], "1500000.00", JAN_5)

    codes = [line.account_code for line in revaluation_plan(session, JAN_31)]

    assert "1301" not in codes
    assert codes == ["1201"]


def test_plan_without_rate_rejects_the_whole_run(
    session: Session, accounts: dict[str, Account]
) -> None:
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_5)
    _fund_usd(session, accounts["usd"], accounts["bank"], "1500000.00", JAN_5)

    with pytest.raises(MissingRateError) as excinfo:
        revaluation_plan(session, JAN_31)

    assert excinfo.value.code == "exchange_rate_missing"


def test_post_revaluation_without_rate_posts_no_entry(
    session: Session, accounts: dict[str, Account]
) -> None:
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_5)
    _fund_usd(session, accounts["usd"], accounts["bank"], "1500000.00", JAN_5)
    before = _entry_count(session)

    with pytest.raises(MissingRateError):
        post_revaluation(session, JAN_31, "4901")

    assert _entry_count(session) == before


def test_post_revaluation_posts_gain_and_second_run_posts_nothing(
    session: Session, accounts: dict[str, Account]
) -> None:
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_5)
    save_exchange_rate(session, "USD", Decimal("16000"), JAN_31)
    _fund_usd(session, accounts["usd"], accounts["bank"], "1500000.00", JAN_5)

    entries = post_revaluation(session, JAN_31, "4901")

    assert len(entries) == 1
    lines = session.scalars(
        select(JournalLine).where(JournalLine.entry_id == entries[0].id)
    ).all()
    by_account = {line.account_id: line for line in lines}
    usd_line = by_account[accounts["usd"].id]
    fx_line = by_account[accounts["fx_income"].id]

    # Gain on a debit-balance asset: debit the USD account, credit the exchange account.
    assert usd_line.debit == Decimal("100000.00")
    assert usd_line.credit == Decimal("0")
    assert fx_line.credit == Decimal("100000.00")
    # A revaluation changes IDR value only, so the foreign quantity stays at zero.
    assert usd_line.foreign_amount == Decimal("0")

    # The foreign balance is unchanged and the IDR book now equals the target.
    after = revaluation_plan(session, JAN_31)
    assert after[0].foreign_balance == Decimal("100.000000")
    assert after[0].difference == Decimal("0")

    assert post_revaluation(session, JAN_31, "4901") == []


def test_post_revaluation_posts_loss_when_rate_falls(
    session: Session, accounts: dict[str, Account]
) -> None:
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_5)
    save_exchange_rate(session, "USD", Decimal("14000"), JAN_31)
    _fund_usd(session, accounts["usd"], accounts["bank"], "1500000.00", JAN_5)

    entries = post_revaluation(session, JAN_31, "5901")

    assert len(entries) == 1
    lines = session.scalars(
        select(JournalLine).where(JournalLine.entry_id == entries[0].id)
    ).all()
    by_account = {line.account_id: line for line in lines}
    # 100 USD at 14,000 is 1,400,000 IDR, so the account is credited 100,000.
    assert by_account[accounts["usd"].id].credit == Decimal("100000.00")
    assert by_account[accounts["fx_expense"].id].debit == Decimal("100000.00")


def test_post_revaluation_skips_zero_difference_accounts(
    session: Session, accounts: dict[str, Account]
) -> None:
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_5)
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_31)
    _fund_usd(session, accounts["usd"], accounts["bank"], "1500000.00", JAN_5)

    assert post_revaluation(session, JAN_31, "4901") == []


def test_post_revaluation_rejects_non_revenue_or_expense_account(
    session: Session, accounts: dict[str, Account]
) -> None:
    save_exchange_rate(session, "USD", Decimal("15000"), JAN_5)
    save_exchange_rate(session, "USD", Decimal("16000"), JAN_31)
    _fund_usd(session, accounts["usd"], accounts["bank"], "1500000.00", JAN_5)
    before = _entry_count(session)

    with pytest.raises(DomainError) as excinfo:
        post_revaluation(session, JAN_31, "1102")

    assert excinfo.value.code == "exchange_account_type_invalid"
    assert _entry_count(session) == before


def test_post_revaluation_rejects_unknown_exchange_account(
    session: Session, accounts: dict[str, Account]
) -> None:
    with pytest.raises(DomainError) as excinfo:
        post_revaluation(session, JAN_31, "9999")

    assert excinfo.value.code == "account_not_found"
