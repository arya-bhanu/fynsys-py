"""Tests for inline account creation from the journal form (Requirement 11).

Uses an in-memory SQLite database with the real ORM schema. The connection
setup below makes SQLite savepoints behave as they do in PostgreSQL, so
rollback tests are meaningful.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from fynsys_py.domain.accounts import AccountType, Classification
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput, UnbalancedEntryError
from fynsys_py.repositories.models import Account, Base, JournalEntry, JournalLine
from fynsys_py.services import inline_accounts
from fynsys_py.services.inline_accounts import (
    NewAccountNotConfirmed,
    ProposedAccount,
    ProposedCodeTaken,
    find_similar_account,
    post_with_new_accounts,
    propose_account,
)

POSTING_DATE = date(2026, 3, 1)


@pytest.fixture
def session():
    engine = create_engine("sqlite://", poolclass=StaticPool)

    # pysqlite does not start a transaction before SAVEPOINT. Take over BEGIN
    # so the savepoints used by the services nest inside one real transaction.
    @event.listens_for(engine, "connect")
    def _disable_pysqlite_begin(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        # The journal_line check constraint calls PostgreSQL's btrim, which SQLite lacks.
        # This matches PostgreSQL's default behavior of trimming spaces only.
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
                    code="1101",
                    name="Kas Brimo 1",
                    account_type="asset",
                    classification="current",
                    is_cash=True,
                ),
                Account(code="4101", name="Gaji", account_type="revenue"),
                Account(code="5101", name="Makan", account_type="expense"),
            ]
        )
        s.commit()
        yield s
    engine.dispose()


def _codes(session: Session) -> list[str]:
    return sorted(session.scalars(select(Account.code)).all())


def _entry_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(JournalEntry))


def _pay_with_new_expense(code: str, name: str, amount: str = "12000.00") -> list[LineInput]:
    return [
        LineInput(account_code=code, side="debit", amount=Decimal(amount)),
        LineInput(account_code="1101", side="credit", amount=Decimal(amount)),
    ]


# Propose (Requirement 11.2)


def test_propose_returns_lowest_unused_code_in_range(session):
    session.add(Account(code="5000", name="Parkir", account_type="expense"))
    session.commit()

    proposal = propose_account(session, "  Minum  ", AccountType.EXPENSE)

    assert proposal.name == "Minum"
    assert proposal.account_type is AccountType.EXPENSE
    assert proposal.proposed_code == "5001"
    assert proposal.classification is None


def test_propose_uses_the_range_of_the_chosen_type(session):
    asset = propose_account(session, "Dompet", AccountType.ASSET)
    revenue = propose_account(session, "Bonus", "revenue")

    assert asset.proposed_code == "1000"
    assert revenue.proposed_code == "4000"


def test_propose_writes_nothing(session):
    before = _codes(session)

    propose_account(session, "Minum", AccountType.EXPENSE)

    assert _codes(session) == before
    assert not session.new
    assert not session.dirty


def test_propose_reports_an_exhausted_range(session, monkeypatch):
    monkeypatch.setitem(
        inline_accounts.ACCOUNT_CODE_RANGES, AccountType.EXPENSE, (5101, 5101)
    )

    with pytest.raises(DomainError) as exc:
        propose_account(session, "Minum", AccountType.EXPENSE)

    assert exc.value.code == "code_range_exhausted"


def test_propose_rejects_an_unknown_account_type(session):
    with pytest.raises(DomainError) as exc:
        propose_account(session, "Minum", "other")

    assert exc.value.code == "invalid_account_type"


# Similar name lookup (Requirement 11.5)


@pytest.mark.parametrize("name", ["makan", "  MAKAN ", "Makan"])
def test_find_similar_ignores_case_and_surrounding_spaces(session, name):
    found = find_similar_account(session, name)

    assert found is not None
    assert found.code == "5101"


def test_find_similar_returns_none_for_a_new_name(session):
    assert find_similar_account(session, "Minum") is None


def test_find_similar_returns_none_for_blank_text(session):
    assert find_similar_account(session, "   ") is None


# Confirmed posting (Requirements 11.3 and 11.4)


def test_confirmed_post_creates_account_and_entry_together(session):
    proposal = propose_account(session, "Minum", AccountType.EXPENSE)

    entry = post_with_new_accounts(
        session,
        POSTING_DATE,
        "Minum es teh",
        _pay_with_new_expense(proposal.proposed_code, "Minum"),
        [proposal],
        confirmed=True,
    )

    created = session.scalar(select(Account).where(Account.code == "5000"))
    assert created is not None
    assert created.name == "Minum"
    assert created.account_type == "expense"
    assert created.classification is None
    assert entry.id is not None
    lines = session.scalars(
        select(JournalLine).where(JournalLine.entry_id == entry.id)
    ).all()
    assert sorted(line.debit for line in lines) == [Decimal("0"), Decimal("12000.00")]


def test_new_asset_gets_the_classification_from_confirmation(session):
    proposal = ProposedAccount(
        name="Dompet",
        account_type=AccountType.ASSET,
        proposed_code="1000",
        classification=Classification.CURRENT,
    )
    lines = [
        LineInput(account_code="1000", side="debit", amount=Decimal("50000.00")),
        LineInput(account_code="4101", side="credit", amount=Decimal("50000.00")),
    ]

    entry = post_with_new_accounts(
        session, POSTING_DATE, "Gaji", lines, [proposal], confirmed=True
    )

    created = session.scalar(select(Account).where(Account.code == "1000"))
    assert created.classification == "current"
    debit_line = session.scalar(
        select(JournalLine).where(
            JournalLine.entry_id == entry.id, JournalLine.account_id == created.id
        )
    )
    assert debit_line.classification == "current"


def test_unconfirmed_proposal_writes_nothing(session):
    proposal = propose_account(session, "Minum", AccountType.EXPENSE)
    accounts_before = _codes(session)
    entries_before = _entry_count(session)

    with pytest.raises(NewAccountNotConfirmed) as exc:
        post_with_new_accounts(
            session,
            POSTING_DATE,
            "Minum es teh",
            _pay_with_new_expense(proposal.proposed_code, "Minum"),
            [proposal],
            confirmed=False,
        )

    assert exc.value.code == "new_account_not_confirmed"
    assert _codes(session) == accounts_before
    assert _entry_count(session) == entries_before


def test_asset_without_classification_is_rejected_and_nothing_is_written(session):
    proposal = propose_account(session, "Dompet", AccountType.ASSET)
    accounts_before = _codes(session)
    lines = [
        LineInput(account_code=proposal.proposed_code, side="debit", amount=Decimal("1.00")),
        LineInput(account_code="4101", side="credit", amount=Decimal("1.00")),
    ]

    with pytest.raises(DomainError) as exc:
        post_with_new_accounts(
            session, POSTING_DATE, "Dompet", lines, [proposal], confirmed=True
        )

    assert exc.value.code == "classification_required"
    assert _codes(session) == accounts_before
    assert _entry_count(session) == 0


def test_classification_on_expense_is_rejected(session):
    proposal = ProposedAccount(
        name="Minum",
        account_type=AccountType.EXPENSE,
        proposed_code="5102",
        classification=Classification.CURRENT,
    )

    with pytest.raises(DomainError) as exc:
        post_with_new_accounts(
            session,
            POSTING_DATE,
            "Minum",
            _pay_with_new_expense("5102", "Minum"),
            [proposal],
            confirmed=True,
        )

    assert exc.value.code == "classification_not_allowed"
    assert "5102" not in _codes(session)


def test_unbalanced_entry_rolls_back_the_new_account(session):
    proposal = propose_account(session, "Minum", AccountType.EXPENSE)
    lines = [
        LineInput(account_code=proposal.proposed_code, side="debit", amount=Decimal("12000.00")),
        LineInput(account_code="1101", side="credit", amount=Decimal("10000.00")),
    ]
    accounts_before = _codes(session)

    with pytest.raises(UnbalancedEntryError):
        post_with_new_accounts(
            session, POSTING_DATE, "Minum", lines, [proposal], confirmed=True
        )

    assert _codes(session) == accounts_before
    assert _entry_count(session) == 0


def test_name_matching_an_existing_account_uses_it_and_creates_nothing(session):
    proposal = propose_account(session, "  makan ", AccountType.EXPENSE)
    accounts_before = _codes(session)

    entry = post_with_new_accounts(
        session,
        POSTING_DATE,
        "Makan siang",
        _pay_with_new_expense(proposal.proposed_code, "makan"),
        [proposal],
        confirmed=True,
    )

    assert _codes(session) == accounts_before
    debit_account_ids = session.scalars(
        select(JournalLine.account_id).where(
            JournalLine.entry_id == entry.id, JournalLine.debit > 0
        )
    ).all()
    existing = session.scalar(select(Account).where(Account.code == "5101"))
    assert debit_account_ids == [existing.id]


# Stale proposal (Requirement 11.7)


def test_taken_proposed_code_returns_a_new_proposal_and_writes_nothing(session):
    proposal = propose_account(session, "Minum", AccountType.EXPENSE)
    assert proposal.proposed_code == "5000"
    # Another account takes the proposed code before the user confirms.
    session.add(Account(code="5000", name="Parkir", account_type="expense"))
    session.commit()
    accounts_before = _codes(session)
    entries_before = _entry_count(session)

    with pytest.raises(ProposedCodeTaken) as exc:
        post_with_new_accounts(
            session,
            POSTING_DATE,
            "Minum",
            _pay_with_new_expense(proposal.proposed_code, "Minum"),
            [proposal],
            confirmed=True,
        )

    fresh = exc.value.new_proposal
    assert exc.value.code == "proposed_code_taken"
    assert fresh.proposed_code == "5001"
    assert fresh.name == "Minum"
    assert exc.value.details["new_proposal"]["proposed_code"] == "5001"
    assert _codes(session) == accounts_before
    assert _entry_count(session) == entries_before
    assert session.scalar(select(Account).where(Account.name == "Minum")) is None
