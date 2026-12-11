"""Integration tests for database constraints and triggers (tasks.md 1.4).

These run against the PostgreSQL database named by DATABASE_URL, after the
Alembic migrations are applied (see conftest.py). Most tests run inside a
transaction that is rolled back. The balance guard fires at COMMIT, so that
test commits, and the balanced-commit test removes its own rows afterwards.
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fynsys_py.repositories.models import (
    Account,
    Adjustment,
    ExchangeRate,
    JournalEntry,
    JournalLine,
    Receipt,
    Reconciliation,
    UnitPrice,
)

POSTING_DATE = date(2026, 1, 15)
AMOUNT = Decimal("100.00")
ZERO = Decimal("0")

FLAG_CONSTRAINTS = {
    "is_cash": "ck_account_is_cash_asset_only",
    "is_investment": "ck_account_is_investment_asset_only",
}


def _code() -> str:
    return f"T{uuid.uuid4().hex[:10]}"


def _account(
    session: Session,
    account_type: str = "asset",
    classification: str | None = "current",
    **flags: bool,
) -> Account:
    account = Account(
        code=_code(),
        name=f"Test {account_type}",
        account_type=account_type,
        classification=classification,
        **flags,
    )
    session.add(account)
    session.flush()
    return account


def _entry(
    session: Session,
    debit_account: Account,
    credit_account: Account,
    amount: Decimal = AMOUNT,
) -> JournalEntry:
    """Add a balanced two-line entry. Balance is checked only at COMMIT."""
    entry = JournalEntry(posting_date=POSTING_DATE, description="test entry")
    session.add(entry)
    session.flush()
    session.add_all(
        [
            JournalLine(
                entry_id=entry.id, account_id=debit_account.id, debit=amount, credit=ZERO
            ),
            JournalLine(
                entry_id=entry.id, account_id=credit_account.id, debit=ZERO, credit=amount
            ),
        ]
    )
    session.flush()
    return entry


def _posted_adjustment(db: Session) -> tuple[Adjustment, JournalEntry, Account, Account]:
    """A posted adjustment that clears a -100.00 reconciliation difference on a cash account."""
    cash = _account(db, is_cash=True)
    offset = _account(db, account_type="expense", classification=None)
    _entry(db, cash, offset)  # the recorded transaction behind the book balance

    reconciliation = Reconciliation(
        account_id=cash.id,
        as_of_date=POSTING_DATE,
        external_balance=ZERO,
        book_balance=AMOUNT,
        difference=-AMOUNT,
        status="unreconciled",
    )
    db.add(reconciliation)
    db.flush()

    adjustment_entry = _entry(db, offset, cash)  # Dr expense, Cr cash
    adjustment = Adjustment(
        reconciliation_id=reconciliation.id,
        journal_entry_id=adjustment_entry.id,
        offset_account_id=offset.id,
        amount=AMOUNT,
        investigation_notes="Bank fee not recorded",
        status="posted",
    )
    db.add(adjustment)
    db.flush()
    return adjustment, adjustment_entry, cash, offset


def _posted_receipt(db: Session) -> Receipt:
    cash = _account(db, is_cash=True)
    offset = _account(db, account_type="expense", classification=None)
    entry = _entry(db, offset, cash)
    receipt = Receipt(
        journal_entry_id=entry.id,
        external_id=f"fynsys/receipts/{uuid.uuid4().hex}",
        file_format="jpg",
        file_bytes=204_800,
        original_filename="struk.jpg",
    )
    db.add(receipt)
    db.flush()
    return receipt


# --- Chart of Accounts (Requirements 1.2, 1.3, 1.4, 13.1) ---------------------


def test_duplicate_account_code_is_rejected(db: Session) -> None:
    """Requirement 1.4: a duplicate code is rejected and the existing account is unchanged."""
    existing = _account(db)
    original_name = existing.name

    with pytest.raises(IntegrityError, match="uq_account_code"):
        with db.begin_nested():
            db.add(
                Account(
                    code=existing.code,
                    name="Duplicate",
                    account_type="asset",
                    classification="current",
                )
            )
            db.flush()

    db.refresh(existing)
    assert existing.name == original_name


@pytest.mark.parametrize(
    ("account_type", "classification"),
    [
        ("asset", None),
        ("liability", None),
        ("equity", "current"),
        ("revenue", "non_current"),
        ("expense", "current"),
    ],
)
def test_classification_presence_follows_account_type(
    db: Session, account_type: str, classification: str | None
) -> None:
    """Requirements 1.2 and 1.3: asset and liability require a classification, others reject one."""
    with pytest.raises(IntegrityError, match="ck_account_classification_presence"):
        with db.begin_nested():
            _account(db, account_type=account_type, classification=classification)


@pytest.mark.parametrize("flag", list(FLAG_CONSTRAINTS))
@pytest.mark.parametrize(
    ("account_type", "classification"),
    [
        ("liability", "current"),
        ("equity", None),
        ("revenue", None),
        ("expense", None),
    ],
)
def test_cash_and_investment_flags_are_rejected_on_non_asset(
    db: Session, flag: str, account_type: str, classification: str | None
) -> None:
    """Requirements 13.1 and 1.2: is_cash and is_investment are allowed only on Asset accounts."""
    with pytest.raises(IntegrityError, match=FLAG_CONSTRAINTS[flag]):
        with db.begin_nested():
            _account(
                db,
                account_type=account_type,
                classification=classification,
                **{flag: True},
            )


@pytest.mark.parametrize("flag", list(FLAG_CONSTRAINTS))
def test_cash_and_investment_flags_are_accepted_on_asset(db: Session, flag: str) -> None:
    """An Asset account may carry is_cash or is_investment."""
    account = _account(db, **{flag: True})
    assert getattr(account, flag) is True


# --- Rates and unit prices (Requirements 7.4, 9.5) ---------------------------


def test_duplicate_exchange_rate_is_rejected(db: Session) -> None:
    """Requirement 7.4: a second rate for the same currency and date is rejected and the first kept."""
    db.add(
        ExchangeRate(currency="USD", rate_date=POSTING_DATE, idr_per_unit=Decimal("15000"))
    )
    db.flush()

    with pytest.raises(IntegrityError, match="uq_exchange_rate_currency_rate_date"):
        with db.begin_nested():
            db.add(
                ExchangeRate(
                    currency="USD", rate_date=POSTING_DATE, idr_per_unit=Decimal("16000")
                )
            )
            db.flush()

    kept = db.scalars(
        select(ExchangeRate.idr_per_unit).where(
            ExchangeRate.currency == "USD", ExchangeRate.rate_date == POSTING_DATE
        )
    ).all()
    assert kept == [Decimal("15000")]


def test_duplicate_unit_price_is_rejected(db: Session) -> None:
    """Requirement 9.5: a second unit price for the same account and date is rejected."""
    fund = _account(db, is_investment=True)
    db.add(UnitPrice(account_id=fund.id, price_date=POSTING_DATE, unit_price=Decimal("500")))
    db.flush()

    with pytest.raises(IntegrityError, match="uq_unit_price_account_id_price_date"):
        with db.begin_nested():
            db.add(
                UnitPrice(account_id=fund.id, price_date=POSTING_DATE, unit_price=Decimal("510"))
            )
            db.flush()

    kept = db.scalars(
        select(UnitPrice.unit_price).where(
            UnitPrice.account_id == fund.id, UnitPrice.price_date == POSTING_DATE
        )
    ).all()
    assert kept == [Decimal("500")]


# --- Balance guard (Requirements 2.5, 2.6; trg_journal_line_balance) ---------


def test_unbalanced_entry_is_rejected_at_commit(live_engine: Engine) -> None:
    """Requirements 2.5 and 2.6: the deferred trigger rejects an unequal entry at COMMIT and reports the difference."""
    with Session(live_engine) as session:
        debit_account = _account(session)
        credit_account = _account(session)
        entry = JournalEntry(posting_date=POSTING_DATE, description="unbalanced")
        session.add(entry)
        session.flush()
        session.add_all(
            [
                JournalLine(
                    entry_id=entry.id,
                    account_id=debit_account.id,
                    debit=Decimal("100.00"),
                    credit=ZERO,
                ),
                JournalLine(
                    entry_id=entry.id,
                    account_id=credit_account.id,
                    debit=ZERO,
                    credit=Decimal("90.00"),
                ),
            ]
        )
        session.flush()  # The balance check is deferred, so flush must succeed.

        with pytest.raises(IntegrityError, match=r"is unbalanced.*differ by 10\.00"):
            session.commit()


def test_balanced_entry_commits_and_is_removed_afterwards(live_engine: Engine) -> None:
    """A balanced entry passes the deferred check at COMMIT. Its rows are deleted afterwards."""
    with Session(live_engine) as session:
        debit_account = _account(session)
        credit_account = _account(session)
        entry = _entry(session, debit_account, credit_account)
        entry_id = entry.id
        account_ids = [debit_account.id, credit_account.id]
        session.commit()

    try:
        with Session(live_engine) as session:
            line_count = session.scalar(
                select(func.count())
                .select_from(JournalLine)
                .where(JournalLine.entry_id == entry_id)
            )
        assert line_count == 2
    finally:
        with Session(live_engine) as session:
            session.execute(delete(JournalLine).where(JournalLine.entry_id == entry_id))
            session.execute(delete(JournalEntry).where(JournalEntry.id == entry_id))
            session.execute(delete(Account).where(Account.id.in_(account_ids)))
            session.commit()


# --- Adjustment immutability (Requirements 5.6, 5.7; trg_adjustment_guard) ---


def test_posted_adjustment_cannot_be_deleted(db: Session) -> None:
    """Requirement 5.6: DELETE on a posted adjustment is blocked by the trigger."""
    adjustment, _, _, _ = _posted_adjustment(db)
    adjustment_id = adjustment.id

    with pytest.raises(IntegrityError, match="cannot be deleted"):
        with db.begin_nested():
            db.delete(adjustment)
            db.flush()

    remaining = db.scalar(
        select(func.count()).select_from(Adjustment).where(Adjustment.id == adjustment_id)
    )
    assert remaining == 1


def test_posted_adjustment_cannot_be_updated(db: Session) -> None:
    """Requirement 5.6: UPDATE on a posted adjustment is blocked by the trigger."""
    adjustment, _, _, _ = _posted_adjustment(db)

    with pytest.raises(IntegrityError, match="cannot be modified"):
        with db.begin_nested():
            adjustment.investigation_notes = "Edited after posting"
            db.flush()


def test_posted_adjustment_can_be_cancelled_with_reversal(db: Session) -> None:
    """Requirement 5.7: cancelling with reversal_entry_id succeeds, and the original entry and row remain."""
    adjustment, adjustment_entry, cash, offset = _posted_adjustment(db)

    reversal = JournalEntry(
        posting_date=POSTING_DATE,
        description="Reversal of adjustment",
        reversal_of_id=adjustment_entry.id,
    )
    db.add(reversal)
    db.flush()
    db.add_all(
        [
            JournalLine(entry_id=reversal.id, account_id=cash.id, debit=AMOUNT, credit=ZERO),
            JournalLine(entry_id=reversal.id, account_id=offset.id, debit=ZERO, credit=AMOUNT),
        ]
    )
    db.flush()

    adjustment.status = "cancelled"
    adjustment.reversal_entry_id = reversal.id
    db.flush()
    db.refresh(adjustment)

    assert adjustment.status == "cancelled"
    assert adjustment.reversal_entry_id == reversal.id
    assert db.get(JournalEntry, adjustment_entry.id) is not None


# --- Receipt immutability (Requirement 10.7; trg_receipt_immutable) ----------


def test_receipt_cannot_be_updated(db: Session) -> None:
    """Requirement 10.7: UPDATE on a receipt is blocked by the trigger."""
    receipt = _posted_receipt(db)

    with pytest.raises(IntegrityError, match="cannot be modified or deleted"):
        with db.begin_nested():
            receipt.original_filename = "renamed.jpg"
            db.flush()


def test_receipt_cannot_be_deleted(db: Session) -> None:
    """Requirement 10.7: DELETE on a receipt is blocked by the trigger."""
    receipt = _posted_receipt(db)
    receipt_id = receipt.id

    with pytest.raises(IntegrityError, match="cannot be modified or deleted"):
        with db.begin_nested():
            db.delete(receipt)
            db.flush()

    remaining = db.scalar(select(func.count()).select_from(Receipt).where(Receipt.id == receipt_id))
    assert remaining == 1


# --- Migration downgrade (task 1.4 last item) --------------------------------


def test_downgrade_to_base_drops_triggers_and_tables(
    live_engine: Engine, alembic_cfg: Config
) -> None:
    """Downgrading to base removes all tables, the three triggers, and their functions."""
    command.downgrade(alembic_cfg, "base")
    try:
        with live_engine.connect() as connection:
            remaining_tables = set(
                connection.execute(
                    text(
                        "SELECT n.nspname || '.' || c.relname FROM pg_class AS c "
                        "JOIN pg_namespace AS n ON n.oid = c.relnamespace "
                        "WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') "
                        "AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
                        "AND n.nspname NOT LIKE 'pg_toast%'"
                    )
                ).scalars()
            )
            triggers = list(
                connection.execute(
                    text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
                ).scalars()
            )
            functions = list(
                connection.execute(
                    text(
                        "SELECT proname FROM pg_proc AS p "
                        "JOIN pg_namespace AS n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'public' AND proname LIKE 'fynsys%'"
                    )
                ).scalars()
            )

        assert remaining_tables <= {"public.alembic_version"}
        assert triggers == []
        assert functions == []
    finally:
        command.upgrade(alembic_cfg, "head")
