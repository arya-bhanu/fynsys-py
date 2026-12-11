"""add immutability triggers and balance guard

Revision ID: b3e9d41c7a10
Revises: 408282a56c45
Create Date: 2026-12-11 17:00:00.000000

Adds three database guards on top of the accounting schema:

1. ``adjustment``: UPDATE and DELETE are blocked on posted rows. The only
   allowed change is the transition to ``cancelled`` that sets
   ``reversal_entry_id`` while every other column stays the same.
2. ``journal_line``: a deferred constraint trigger checks, at commit time, that
   the debit total and the credit total of each affected journal entry match.
3. ``receipt``: UPDATE and DELETE are blocked. A receipt is written in the same
   transaction as its journal entry and is never changed afterwards.

Errors use SQLSTATE 23000 (integrity_constraint_violation) for the immutability
guards and 23514 (check_violation) for the balance guard.

Each function builds its error message with ``||`` instead of ``RAISE`` format
placeholders. Alembic escapes ``%`` in ``op.execute`` text, which would break
placeholders in the generated SQL.
"""

from collections.abc import Sequence

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "b3e9d41c7a10"
down_revision: str | None = "408282a56c45"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_STATEMENTS: tuple[str, ...] = (
    # --- adjustment immutability -------------------------------------------
    """
    CREATE OR REPLACE FUNCTION fynsys_guard_posted_adjustment()
    RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    BEGIN
        IF TG_OP = 'DELETE' THEN
            IF OLD.status = 'posted' THEN
                RAISE EXCEPTION USING
                    MESSAGE = 'posted adjustment ' || OLD.id || ' cannot be deleted',
                    ERRCODE = 'integrity_constraint_violation';
            END IF;
            RETURN OLD;
        END IF;

        IF OLD.status = 'posted'
           AND NEW.status = 'cancelled'
           AND NEW.reversal_entry_id IS NOT NULL
           AND ROW(NEW.id, NEW.reconciliation_id, NEW.journal_entry_id,
                   NEW.offset_account_id, NEW.amount, NEW.investigation_notes)
               IS NOT DISTINCT FROM
               ROW(OLD.id, OLD.reconciliation_id, OLD.journal_entry_id,
                   OLD.offset_account_id, OLD.amount, OLD.investigation_notes)
        THEN
            RETURN NEW;
        END IF;

        IF OLD.status = 'posted' THEN
            RAISE EXCEPTION USING
                MESSAGE = 'posted adjustment ' || OLD.id || ' cannot be modified',
                ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END;
    $$
    """,
    """
    CREATE TRIGGER trg_adjustment_guard
    BEFORE UPDATE OR DELETE ON adjustment
    FOR EACH ROW
    EXECUTE FUNCTION fynsys_guard_posted_adjustment()
    """,
    # --- journal entry balance guard ---------------------------------------
    """
    CREATE OR REPLACE FUNCTION fynsys_assert_entry_balanced(p_entry_id integer)
    RETURNS void
    LANGUAGE plpgsql
    AS $$
    DECLARE
        total_debit numeric(18, 2);
        total_credit numeric(18, 2);
    BEGIN
        SELECT COALESCE(SUM(debit), 0), COALESCE(SUM(credit), 0)
          INTO total_debit, total_credit
          FROM journal_line
         WHERE entry_id = p_entry_id;

        IF total_debit <> total_credit THEN
            RAISE EXCEPTION USING
                MESSAGE = 'journal entry ' || p_entry_id
                    || ' is unbalanced: debit ' || total_debit
                    || ' and credit ' || total_credit
                    || ' differ by ' || (total_debit - total_credit),
                ERRCODE = 'check_violation';
        END IF;
    END;
    $$
    """,
    """
    CREATE OR REPLACE FUNCTION fynsys_journal_line_balance_check()
    RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    BEGIN
        IF TG_OP IN ('UPDATE', 'DELETE') THEN
            IF TG_OP = 'DELETE' OR OLD.entry_id IS DISTINCT FROM NEW.entry_id THEN
                PERFORM fynsys_assert_entry_balanced(OLD.entry_id);
            END IF;
        END IF;

        IF TG_OP IN ('INSERT', 'UPDATE') THEN
            PERFORM fynsys_assert_entry_balanced(NEW.entry_id);
        END IF;

        RETURN NULL;
    END;
    $$
    """,
    """
    CREATE CONSTRAINT TRIGGER trg_journal_line_balance
    AFTER INSERT OR UPDATE OR DELETE ON journal_line
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION fynsys_journal_line_balance_check()
    """,
    # --- receipt immutability ----------------------------------------------
    """
    CREATE OR REPLACE FUNCTION fynsys_block_receipt_change()
    RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    BEGIN
        RAISE EXCEPTION USING
            MESSAGE = 'receipt ' || OLD.id
                || ' of a posted journal entry cannot be modified or deleted',
            ERRCODE = 'integrity_constraint_violation';
    END;
    $$
    """,
    """
    CREATE TRIGGER trg_receipt_immutable
    BEFORE UPDATE OR DELETE ON receipt
    FOR EACH ROW
    EXECUTE FUNCTION fynsys_block_receipt_change()
    """,
)


DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TRIGGER IF EXISTS trg_receipt_immutable ON receipt",
    "DROP FUNCTION IF EXISTS fynsys_block_receipt_change()",
    "DROP TRIGGER IF EXISTS trg_journal_line_balance ON journal_line",
    "DROP FUNCTION IF EXISTS fynsys_journal_line_balance_check()",
    "DROP FUNCTION IF EXISTS fynsys_assert_entry_balanced(integer)",
    "DROP TRIGGER IF EXISTS trg_adjustment_guard ON adjustment",
    "DROP FUNCTION IF EXISTS fynsys_guard_posted_adjustment()",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
