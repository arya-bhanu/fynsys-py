"""SQLAlchemy ORM models for the Simple Accounting System.

The Alembic migration under ``migrations/versions`` is the source of truth for
the schema. Keep this module and that migration in sync.

Money uses ``NUMERIC``, never floats:
- IDR amounts use ``NUMERIC(18,2)``.
- Foreign amounts, units, unit prices, and exchange rates use ``NUMERIC(18,6)``.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MONEY = Numeric(18, 2)
DECIMAL6 = Numeric(18, 6)

RECEIPT_MAX_BYTES = 5 * 1024 * 1024


class Base(DeclarativeBase):
    """Declarative base for all accounting tables."""


class Account(Base):
    """One entry in the Chart of Accounts.

    ``classification`` is required for asset and liability accounts and must be
    NULL for equity, revenue, and expense accounts.
    """

    __tablename__ = "account"
    __table_args__ = (
        UniqueConstraint("code", name="uq_account_code"),
        CheckConstraint(
            "account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')",
            name="ck_account_account_type",
        ),
        CheckConstraint(
            "classification IS NULL OR classification IN ('current', 'non_current')",
            name="ck_account_classification",
        ),
        CheckConstraint(
            "(account_type IN ('asset', 'liability') AND classification IS NOT NULL) "
            "OR (account_type NOT IN ('asset', 'liability') AND classification IS NULL)",
            name="ck_account_classification_presence",
        ),
        CheckConstraint(
            "NOT is_cash OR account_type = 'asset'",
            name="ck_account_is_cash_asset_only",
        ),
        CheckConstraint(
            "NOT is_investment OR account_type = 'asset'",
            name="ck_account_is_investment_asset_only",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    account_type: Mapped[str] = mapped_column(String(20))
    classification: Mapped[str | None] = mapped_column(String(20))
    allow_override: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    currency: Mapped[str] = mapped_column(
        String(3), default="IDR", server_default=text("'IDR'")
    )
    is_investment: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    is_cash: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )


class JournalEntry(Base):
    """A balanced transaction. ``reversal_of_id`` links a Reversal to its original."""

    __tablename__ = "journal_entry"
    __table_args__ = (
        UniqueConstraint("reversal_of_id", name="uq_journal_entry_reversal_of_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    posting_date: Mapped[date] = mapped_column(Date, index=True)
    description: Mapped[str] = mapped_column(String(500))
    reversal_of_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entry.id"))


class JournalLine(Base):
    """One debit or credit line of a journal entry.

    ``classification`` is a snapshot taken at posting time. ``foreign_amount``
    and ``exchange_rate`` are set only for lines on a foreign currency account.
    """

    __tablename__ = "journal_line"
    __table_args__ = (
        CheckConstraint("debit >= 0", name="ck_journal_line_debit_non_negative"),
        CheckConstraint("credit >= 0", name="ck_journal_line_credit_non_negative"),
        CheckConstraint(
            "(debit > 0 AND credit = 0) OR (debit = 0 AND credit > 0)",
            name="ck_journal_line_exactly_one_side",
        ),
        CheckConstraint(
            "classification IS NULL OR classification IN ('current', 'non_current')",
            name="ck_journal_line_classification",
        ),
        CheckConstraint(
            "(foreign_amount IS NULL AND exchange_rate IS NULL) "
            "OR (foreign_amount IS NOT NULL AND exchange_rate IS NOT NULL)",
            name="ck_journal_line_foreign_pair",
        ),
        CheckConstraint(
            "exchange_rate IS NULL OR exchange_rate > 0",
            name="ck_journal_line_exchange_rate_positive",
        ),
        CheckConstraint(
            "override_reason IS NULL OR btrim(override_reason) <> ''",
            name="ck_journal_line_override_reason_not_blank",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entry.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    debit: Mapped[Decimal] = mapped_column(MONEY, default=0, server_default=text("0"))
    credit: Mapped[Decimal] = mapped_column(MONEY, default=0, server_default=text("0"))
    foreign_amount: Mapped[Decimal | None] = mapped_column(DECIMAL6)
    exchange_rate: Mapped[Decimal | None] = mapped_column(DECIMAL6)
    classification: Mapped[str | None] = mapped_column(String(20))
    override_reason: Mapped[str | None] = mapped_column(String(500))


class ExchangeRate(Base):
    """IDR per one unit of ``currency`` on ``rate_date``."""

    __tablename__ = "exchange_rate"
    __table_args__ = (
        UniqueConstraint(
            "currency", "rate_date", name="uq_exchange_rate_currency_rate_date"
        ),
        CheckConstraint("idr_per_unit > 0", name="ck_exchange_rate_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    currency: Mapped[str] = mapped_column(String(3))
    rate_date: Mapped[date] = mapped_column(Date)
    idr_per_unit: Mapped[Decimal] = mapped_column(DECIMAL6)


class UnitPrice(Base):
    """Price of one unit of an investment account, in that account's currency."""

    __tablename__ = "unit_price"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "price_date", name="uq_unit_price_account_id_price_date"
        ),
        CheckConstraint("unit_price > 0", name="ck_unit_price_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    price_date: Mapped[date] = mapped_column(Date)
    unit_price: Mapped[Decimal] = mapped_column(DECIMAL6)


class InvestmentLot(Base):
    """One purchase of investment units. Units are tracked outside the journal."""

    __tablename__ = "investment_lot"
    __table_args__ = (
        CheckConstraint("units > 0", name="ck_investment_lot_units_positive"),
        CheckConstraint(
            "acquisition_cost > 0", name="ck_investment_lot_acquisition_cost_positive"
        ),
        CheckConstraint(
            "transaction_fee >= 0", name="ck_investment_lot_transaction_fee_non_negative"
        ),
        CheckConstraint(
            "purchase_unit_price > 0", name="ck_investment_lot_unit_price_positive"
        ),
        CheckConstraint(
            "purchase_rate > 0", name="ck_investment_lot_rate_positive"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    journal_entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entry.id"))
    purchase_date: Mapped[date] = mapped_column(Date)
    units: Mapped[Decimal] = mapped_column(DECIMAL6)
    acquisition_cost: Mapped[Decimal] = mapped_column(MONEY)
    transaction_fee: Mapped[Decimal] = mapped_column(MONEY)
    purchase_unit_price: Mapped[Decimal] = mapped_column(DECIMAL6)
    purchase_rate: Mapped[Decimal] = mapped_column(DECIMAL6)


class Reconciliation(Base):
    """Comparison of an asset account's book balance with an external balance."""

    __tablename__ = "reconciliation"
    __table_args__ = (
        CheckConstraint(
            "status IN ('unreconciled', 'reconciled')",
            name="ck_reconciliation_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    as_of_date: Mapped[date] = mapped_column(Date)
    external_balance: Mapped[Decimal] = mapped_column(MONEY)
    book_balance: Mapped[Decimal] = mapped_column(MONEY)
    difference: Mapped[Decimal] = mapped_column(MONEY)
    status: Mapped[str] = mapped_column(
        String(20), default="unreconciled", server_default=text("'unreconciled'")
    )


class Adjustment(Base):
    """Posted entry that clears a reconciliation difference.

    A posted adjustment is never edited or deleted. Cancelling it sets
    ``status`` to ``cancelled`` and fills ``reversal_entry_id``. The database
    trigger ``trg_adjustment_guard`` (migration ``b3e9d41c7a10``) enforces this.
    """

    __tablename__ = "adjustment"
    __table_args__ = (
        UniqueConstraint("journal_entry_id", name="uq_adjustment_journal_entry_id"),
        CheckConstraint("amount > 0", name="ck_adjustment_amount_positive"),
        CheckConstraint(
            "btrim(investigation_notes) <> ''",
            name="ck_adjustment_investigation_notes_not_blank",
        ),
        CheckConstraint(
            "status IN ('posted', 'cancelled')", name="ck_adjustment_status"
        ),
        CheckConstraint(
            "(status = 'cancelled' AND reversal_entry_id IS NOT NULL) "
            "OR (status = 'posted' AND reversal_entry_id IS NULL)",
            name="ck_adjustment_reversal_matches_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reconciliation_id: Mapped[int] = mapped_column(
        ForeignKey("reconciliation.id"), index=True
    )
    journal_entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entry.id"))
    offset_account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    investigation_notes: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(20), default="posted", server_default=text("'posted'")
    )
    reversal_entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("journal_entry.id")
    )


class Receipt(Base):
    """Metadata of the receipt file stored in external image storage.

    The file itself lives in Cloudinary. ``external_id`` is its public ID.
    """

    __tablename__ = "receipt"
    __table_args__ = (
        UniqueConstraint("journal_entry_id", name="uq_receipt_journal_entry_id"),
        CheckConstraint(
            f"file_bytes > 0 AND file_bytes <= {RECEIPT_MAX_BYTES}",
            name="ck_receipt_file_bytes_limit",
        ),
        CheckConstraint(
            "file_format IN ('jpg', 'png', 'pdf')", name="ck_receipt_file_format"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    journal_entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entry.id"))
    external_id: Mapped[str] = mapped_column(String(255))
    file_format: Mapped[str] = mapped_column(String(10))
    file_bytes: Mapped[int] = mapped_column(Integer)
    original_filename: Mapped[str] = mapped_column(String(255))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
