"""Tests for reconciliation adjustments: create, cancel, and list (Requirements 5.1-5.8).

Uses an in-memory SQLite database with the real ORM tables. SQLite does not run
the PostgreSQL triggers from migration ``b3e9d41c7a10``, so the immutability and
balance guards are covered only by the PostgreSQL integration tests. These tests
check the service-layer rules and the balances that result from them.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import (
    Account,
    Adjustment,
    Base,
    JournalEntry,
    JournalLine,
    Reconciliation,
)
from fynsys_py.services.adjustments import (
    AdjustmentInput,
    cancel_adjustment,
    create_adjustment,
    list_adjustments,
)
from fynsys_py.services.reconciliation import get_book_balance

TABLES = [
    Account.__table__,
    JournalEntry.__table__,
    JournalLine.__table__,
    Reconciliation.__table__,
    Adjustment.__table__,
]


def _sqlite_btrim(value):  # type: ignore[no-untyped-def]
    # SQLite lacks PostgreSQL's btrim, which the CHECK constraints use.
    return None if value is None else value.strip(" ")


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _register_btrim(dbapi_connection, _record) -> None:  # type: ignore[no-untyped-def]
        dbapi_connection.create_function("btrim", 1, _sqlite_btrim)

    Base.metadata.create_all(engine, tables=TABLES)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as s:
        yield s


def make_account(session: Session, code: str, account_type: str = "asset") -> Account:
    classification = "current" if account_type in ("asset", "liability") else None
    account = Account(
        code=code,
        name=f"Account {code}",
        account_type=account_type,
        classification=classification,
    )
    session.add(account)
    session.flush()
    return account


def post_raw(session: Session, posted: date, lines: list[tuple[Account, str, str]]) -> None:
    """Insert an entry directly, bypassing the service. Each tuple is (account, debit, credit)."""
    entry = JournalEntry(posting_date=posted, description="seed entry")
    session.add(entry)
    session.flush()
    for account, debit, credit in lines:
        session.add(
            JournalLine(
                entry_id=entry.id,
                account_id=account.id,
                debit=Decimal(debit),
                credit=Decimal(credit),
            )
        )
    session.flush()


def make_reconciliation(
    session: Session, account: Account, external: str, as_of: date = date(2026, 1, 31)
) -> Reconciliation:
    rec = Reconciliation(
        account_id=account.id,
        as_of_date=as_of,
        external_balance=Decimal(external),
        book_balance=Decimal("0"),
        difference=Decimal("0"),
        status="unreconciled",
    )
    session.add(rec)
    session.commit()
    return rec


@pytest.fixture
def ledger(session: Session):  # type: ignore[no-untyped-def]
    """Bank account with 1000.00 booked from income, and an external balance of 1200.00."""
    bank = make_account(session, "1101")
    income = make_account(session, "4001", "revenue")
    bank_fees = make_account(session, "5201", "expense")
    post_raw(session, date(2026, 1, 5), [(bank, "1000.00", "0"), (income, "0", "1000.00")])
    rec = make_reconciliation(session, bank, "1200.00")
    return {"bank": bank, "income": income, "fees": bank_fees, "rec": rec}


def _entry_lines(session: Session, entry_id: int) -> list[tuple[str, Decimal, Decimal]]:
    rows = session.execute(
        select(Account.code, JournalLine.debit, JournalLine.credit)
        .join(Account, JournalLine.account_id == Account.id)
        .where(JournalLine.entry_id == entry_id)
        .order_by(JournalLine.id)
    ).all()
    return [(code, debit, credit) for code, debit, credit in rows]


def _entry_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(JournalEntry))


# --- create_adjustment ----------------------------------------------------


def test_positive_difference_debits_asset_and_credits_offset(session: Session, ledger) -> None:
    adjustment = create_adjustment(
        session,
        AdjustmentInput(ledger["rec"].id, "5201", "Bank fee missing from ledger"),
    )

    assert adjustment.status == "posted"
    assert adjustment.amount == Decimal("200.00")
    assert _entry_lines(session, adjustment.journal_entry_id) == [
        ("1101", Decimal("200.00"), Decimal("0")),
        ("5201", Decimal("0"), Decimal("200.00")),
    ]


def test_adjustment_closes_difference_and_marks_reconciled(session: Session, ledger) -> None:
    create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Interest credited"))

    rec = session.get(Reconciliation, ledger["rec"].id)
    assert rec.book_balance == Decimal("1200.00")
    assert rec.difference == Decimal("0.00")
    assert rec.status == "reconciled"


def test_negative_difference_credits_asset_and_debits_offset(session: Session) -> None:
    bank = make_account(session, "1101")
    income = make_account(session, "4001", "revenue")
    post_raw(session, date(2026, 1, 5), [(bank, "1000.00", "0"), (income, "0", "1000.00")])
    rec = make_reconciliation(session, bank, "900.00")

    adjustment = create_adjustment(
        session, AdjustmentInput(rec.id, "4001", "Duplicate deposit reversed")
    )

    assert adjustment.amount == Decimal("100.00")
    assert _entry_lines(session, adjustment.journal_entry_id) == [
        ("1101", Decimal("0"), Decimal("100.00")),
        ("4001", Decimal("100.00"), Decimal("0")),
    ]
    assert session.get(Reconciliation, rec.id).status == "reconciled"


def test_adjustment_is_dated_on_as_of_date(session: Session, ledger) -> None:
    adjustment = create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Fee"))

    entry = session.get(JournalEntry, adjustment.journal_entry_id)
    assert entry.posting_date == date(2026, 1, 31)


def test_notes_are_stored_trimmed(session: Session, ledger) -> None:
    adjustment = create_adjustment(
        session, AdjustmentInput(ledger["rec"].id, "5201", "  Fee from statement  ")
    )

    assert adjustment.investigation_notes == "Fee from statement"


@pytest.mark.parametrize("notes", ["", "   ", "\t\n"])
def test_blank_notes_are_rejected_without_posting(session: Session, ledger, notes: str) -> None:
    with pytest.raises(DomainError) as excinfo:
        create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", notes))

    assert excinfo.value.code == "investigation_notes_required"
    assert _entry_count(session) == 1  # only the seed entry
    assert session.scalar(select(func.count()).select_from(Adjustment)) == 0


def test_reconciled_reconciliation_rejects_adjustment(session: Session, ledger) -> None:
    create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "First fix"))
    entries_before = _entry_count(session)

    with pytest.raises(DomainError) as excinfo:
        create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Second fix"))

    assert excinfo.value.code == "reconciliation_already_closed"
    assert _entry_count(session) == entries_before


def test_unknown_offset_account_is_rejected_without_posting(session: Session, ledger) -> None:
    with pytest.raises(DomainError) as excinfo:
        create_adjustment(session, AdjustmentInput(ledger["rec"].id, "9999", "Fee"))

    assert excinfo.value.code == "account_not_found"
    assert _entry_count(session) == 1


def test_offset_account_equal_to_reconciled_account_is_rejected(session: Session, ledger) -> None:
    with pytest.raises(DomainError) as excinfo:
        create_adjustment(session, AdjustmentInput(ledger["rec"].id, "1101", "Fee"))

    assert excinfo.value.code == "offset_account_same_as_reconciled"
    assert _entry_count(session) == 1


def test_unknown_reconciliation_is_rejected(session: Session, ledger) -> None:
    with pytest.raises(DomainError) as excinfo:
        create_adjustment(session, AdjustmentInput(999, "5201", "Fee"))

    assert excinfo.value.code == "reconciliation_not_found"


def test_adjustment_on_liability_reconciliation_is_rejected(session: Session) -> None:
    loan = make_account(session, "2101", "liability")
    rec = make_reconciliation(session, loan, "500.00")

    with pytest.raises(DomainError) as excinfo:
        create_adjustment(session, AdjustmentInput(rec.id, "5201", "Fee"))

    assert excinfo.value.code == "reconciliation_requires_asset"


# --- cancel_adjustment ----------------------------------------------------


def test_cancel_restores_book_balance_and_reopens_reconciliation(session: Session, ledger) -> None:
    bank = ledger["bank"]
    adjustment = create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Fee"))
    assert get_book_balance(session, bank.id, date(2026, 1, 31)) == Decimal("1200.00")

    reversal = cancel_adjustment(session, adjustment.id)

    assert get_book_balance(session, bank.id, date(2026, 1, 31)) == Decimal("1000.00")
    rec = session.get(Reconciliation, ledger["rec"].id)
    assert rec.difference == Decimal("200.00")
    assert rec.status == "unreconciled"
    assert reversal.reversal_of_id == adjustment.journal_entry_id


def test_reversal_swaps_sides_and_keeps_original_date(session: Session, ledger) -> None:
    adjustment = create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Fee"))

    reversal = cancel_adjustment(session, adjustment.id)

    assert reversal.posting_date == date(2026, 1, 31)
    assert _entry_lines(session, reversal.id) == [
        ("1101", Decimal("0"), Decimal("200.00")),
        ("5201", Decimal("200.00"), Decimal("0")),
    ]


def test_cancel_keeps_original_adjustment_and_entry(session: Session, ledger) -> None:
    adjustment = create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Fee"))
    original_entry_id = adjustment.journal_entry_id
    original_lines = _entry_lines(session, original_entry_id)

    reversal = cancel_adjustment(session, adjustment.id)

    row = session.get(Adjustment, adjustment.id)
    assert row is not None
    assert row.status == "cancelled"
    assert row.reversal_entry_id == reversal.id
    assert row.journal_entry_id == original_entry_id
    assert row.amount == Decimal("200.00")
    assert row.investigation_notes == "Fee"
    assert _entry_lines(session, original_entry_id) == original_lines


def test_cancelling_twice_is_rejected_and_posts_no_second_reversal(
    session: Session, ledger
) -> None:
    adjustment = create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Fee"))
    cancel_adjustment(session, adjustment.id)
    entries_before = _entry_count(session)

    with pytest.raises(DomainError) as excinfo:
        cancel_adjustment(session, adjustment.id)

    assert excinfo.value.code == "adjustment_already_cancelled"
    assert _entry_count(session) == entries_before


def test_cancel_unknown_adjustment_is_rejected(session: Session, ledger) -> None:
    with pytest.raises(DomainError) as excinfo:
        cancel_adjustment(session, 999)

    assert excinfo.value.code == "adjustment_not_found"


def test_cancelled_adjustment_allows_a_new_adjustment(session: Session, ledger) -> None:
    first = create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Wrong fee"))
    cancel_adjustment(session, first.id)

    second = create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Right fee"))

    assert second.status == "posted"
    assert session.get(Reconciliation, ledger["rec"].id).status == "reconciled"


# --- list_adjustments -----------------------------------------------------


def test_list_shows_date_amount_offset_notes_and_status(session: Session, ledger) -> None:
    first = create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Bank fee"))
    cancel_adjustment(session, first.id)
    create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Corrected fee"))

    views = list_adjustments(session, ledger["rec"].id)

    assert [v.adjustment_id for v in views] == [first.id, first.id + 1]
    cancelled, posted = views
    assert cancelled.status == "cancelled"
    assert cancelled.reversal_entry_id is not None
    assert posted.status == "posted"
    assert posted.reversal_entry_id is None
    for view in views:
        assert view.posting_date == date(2026, 1, 31)
        assert view.amount == Decimal("200.00")
        assert view.offset_account_code == "5201"
        assert view.offset_account_name == "Account 5201"
    assert posted.investigation_notes == "Corrected fee"


def test_list_only_returns_adjustments_of_the_given_reconciliation(session: Session, ledger) -> None:
    create_adjustment(session, AdjustmentInput(ledger["rec"].id, "5201", "Fee"))
    other_bank = make_account(session, "1102")
    other = make_reconciliation(session, other_bank, "0")

    assert list_adjustments(session, other.id) == []
    assert len(list_adjustments(session, ledger["rec"].id)) == 1


def test_list_unknown_reconciliation_is_rejected(session: Session) -> None:
    with pytest.raises(DomainError) as excinfo:
        list_adjustments(session, 999)

    assert excinfo.value.code == "reconciliation_not_found"
