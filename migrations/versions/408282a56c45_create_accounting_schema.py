"""create accounting schema

Revision ID: 408282a56c45
Revises: 
Create Date: 2026-12-11 16:20:39.519966

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '408282a56c45'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("account_type", sa.String(length=20), nullable=False),
        sa.Column("classification", sa.String(length=20), nullable=True),
        sa.Column(
            "allow_override",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "currency",
            sa.String(length=3),
            nullable=False,
            server_default=sa.text("'IDR'"),
        ),
        sa.Column(
            "is_investment",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "is_cash",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.UniqueConstraint("code", name="uq_account_code"),
        sa.CheckConstraint(
            "account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')",
            name="ck_account_account_type",
        ),
        sa.CheckConstraint(
            "classification IS NULL OR classification IN ('current', 'non_current')",
            name="ck_account_classification",
        ),
        sa.CheckConstraint(
            "(account_type IN ('asset', 'liability') AND classification IS NOT NULL) "
            "OR (account_type NOT IN ('asset', 'liability') AND classification IS NULL)",
            name="ck_account_classification_presence",
        ),
        sa.CheckConstraint(
            "NOT is_cash OR account_type = 'asset'",
            name="ck_account_is_cash_asset_only",
        ),
        sa.CheckConstraint(
            "NOT is_investment OR account_type = 'asset'",
            name="ck_account_is_investment_asset_only",
        ),
    )

    op.create_table(
        "journal_entry",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("posting_date", sa.Date(), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("reversal_of_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["reversal_of_id"], ["journal_entry.id"]),
        sa.UniqueConstraint("reversal_of_id", name="uq_journal_entry_reversal_of_id"),
    )
    op.create_index(
        "ix_journal_entry_posting_date", "journal_entry", ["posting_date"]
    )

    op.create_table(
        "journal_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entry_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column(
            "debit",
            sa.Numeric(precision=18, scale=2),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "credit",
            sa.Numeric(precision=18, scale=2),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("foreign_amount", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("exchange_rate", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("classification", sa.String(length=20), nullable=True),
        sa.Column("override_reason", sa.String(length=500), nullable=True),
        sa.ForeignKeyConstraint(["entry_id"], ["journal_entry.id"]),
        sa.ForeignKeyConstraint(["account_id"], ["account.id"]),
        sa.CheckConstraint("debit >= 0", name="ck_journal_line_debit_non_negative"),
        sa.CheckConstraint("credit >= 0", name="ck_journal_line_credit_non_negative"),
        sa.CheckConstraint(
            "(debit > 0 AND credit = 0) OR (debit = 0 AND credit > 0)",
            name="ck_journal_line_exactly_one_side",
        ),
        sa.CheckConstraint(
            "classification IS NULL OR classification IN ('current', 'non_current')",
            name="ck_journal_line_classification",
        ),
        sa.CheckConstraint(
            "(foreign_amount IS NULL AND exchange_rate IS NULL) "
            "OR (foreign_amount IS NOT NULL AND exchange_rate IS NOT NULL)",
            name="ck_journal_line_foreign_pair",
        ),
        sa.CheckConstraint(
            "exchange_rate IS NULL OR exchange_rate > 0",
            name="ck_journal_line_exchange_rate_positive",
        ),
        sa.CheckConstraint(
            "override_reason IS NULL OR btrim(override_reason) <> ''",
            name="ck_journal_line_override_reason_not_blank",
        ),
    )
    op.create_index("ix_journal_line_entry_id", "journal_line", ["entry_id"])
    op.create_index("ix_journal_line_account_id", "journal_line", ["account_id"])

    op.create_table(
        "exchange_rate",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("rate_date", sa.Date(), nullable=False),
        sa.Column("idr_per_unit", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.UniqueConstraint(
            "currency", "rate_date", name="uq_exchange_rate_currency_rate_date"
        ),
        sa.CheckConstraint("idr_per_unit > 0", name="ck_exchange_rate_positive"),
    )

    op.create_table(
        "unit_price",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("price_date", sa.Date(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["account.id"]),
        sa.UniqueConstraint(
            "account_id", "price_date", name="uq_unit_price_account_id_price_date"
        ),
        sa.CheckConstraint("unit_price > 0", name="ck_unit_price_positive"),
    )

    op.create_table(
        "investment_lot",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("journal_entry_id", sa.Integer(), nullable=False),
        sa.Column("purchase_date", sa.Date(), nullable=False),
        sa.Column("units", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("acquisition_cost", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("transaction_fee", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("purchase_unit_price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("purchase_rate", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["account.id"]),
        sa.ForeignKeyConstraint(["journal_entry_id"], ["journal_entry.id"]),
        sa.CheckConstraint("units > 0", name="ck_investment_lot_units_positive"),
        sa.CheckConstraint(
            "acquisition_cost > 0", name="ck_investment_lot_acquisition_cost_positive"
        ),
        sa.CheckConstraint(
            "transaction_fee >= 0", name="ck_investment_lot_transaction_fee_non_negative"
        ),
        sa.CheckConstraint(
            "purchase_unit_price > 0", name="ck_investment_lot_unit_price_positive"
        ),
        sa.CheckConstraint("purchase_rate > 0", name="ck_investment_lot_rate_positive"),
    )
    op.create_index("ix_investment_lot_account_id", "investment_lot", ["account_id"])

    op.create_table(
        "reconciliation",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("external_balance", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("book_balance", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("difference", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'unreconciled'"),
        ),
        sa.ForeignKeyConstraint(["account_id"], ["account.id"]),
        sa.CheckConstraint(
            "status IN ('unreconciled', 'reconciled')",
            name="ck_reconciliation_status",
        ),
    )
    op.create_index("ix_reconciliation_account_id", "reconciliation", ["account_id"])

    op.create_table(
        "adjustment",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reconciliation_id", sa.Integer(), nullable=False),
        sa.Column("journal_entry_id", sa.Integer(), nullable=False),
        sa.Column("offset_account_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("investigation_notes", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'posted'"),
        ),
        sa.Column("reversal_entry_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["reconciliation_id"], ["reconciliation.id"]),
        sa.ForeignKeyConstraint(["journal_entry_id"], ["journal_entry.id"]),
        sa.ForeignKeyConstraint(["offset_account_id"], ["account.id"]),
        sa.ForeignKeyConstraint(["reversal_entry_id"], ["journal_entry.id"]),
        sa.UniqueConstraint("journal_entry_id", name="uq_adjustment_journal_entry_id"),
        sa.CheckConstraint("amount > 0", name="ck_adjustment_amount_positive"),
        sa.CheckConstraint(
            "btrim(investigation_notes) <> ''",
            name="ck_adjustment_investigation_notes_not_blank",
        ),
        sa.CheckConstraint("status IN ('posted', 'cancelled')", name="ck_adjustment_status"),
        sa.CheckConstraint(
            "(status = 'cancelled' AND reversal_entry_id IS NOT NULL) "
            "OR (status = 'posted' AND reversal_entry_id IS NULL)",
            name="ck_adjustment_reversal_matches_status",
        ),
    )
    op.create_index("ix_adjustment_reconciliation_id", "adjustment", ["reconciliation_id"])

    op.create_table(
        "receipt",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("journal_entry_id", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("file_format", sa.String(length=10), nullable=False),
        sa.Column("file_bytes", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["journal_entry_id"], ["journal_entry.id"]),
        sa.UniqueConstraint("journal_entry_id", name="uq_receipt_journal_entry_id"),
        sa.CheckConstraint(
            "file_bytes > 0 AND file_bytes <= 5242880",
            name="ck_receipt_file_bytes_limit",
        ),
        sa.CheckConstraint(
            "file_format IN ('jpg', 'png', 'pdf')", name="ck_receipt_file_format"
        ),
    )


def downgrade() -> None:
    op.drop_table("receipt")
    op.drop_index("ix_adjustment_reconciliation_id", table_name="adjustment")
    op.drop_table("adjustment")
    op.drop_index("ix_reconciliation_account_id", table_name="reconciliation")
    op.drop_table("reconciliation")
    op.drop_index("ix_investment_lot_account_id", table_name="investment_lot")
    op.drop_table("investment_lot")
    op.drop_table("unit_price")
    op.drop_table("exchange_rate")
    op.drop_index("ix_journal_line_account_id", table_name="journal_line")
    op.drop_index("ix_journal_line_entry_id", table_name="journal_line")
    op.drop_table("journal_line")
    op.drop_index("ix_journal_entry_posting_date", table_name="journal_entry")
    op.drop_table("journal_entry")
    op.drop_table("account")
