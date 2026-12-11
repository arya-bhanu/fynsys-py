"""Reconciliation adjustments: create, cancel, and list (Requirement 5).

An adjustment posts a Journal_Entry for the Reconciliation_Difference against an
offset account. The adjustment row is never edited. Cancelling it posts a
Reversal and changes only ``status`` and ``reversal_entry_id`` on the row.

Transaction note: ``post_journal_entry`` commits its own transaction. The
adjustment row and the reversal link are written in a second transaction after
the journal entry is committed. A failure in that second step leaves the
journal entry posted without its adjustment row (or, for cancel, a reversal
without its link). See the module-level notes in the task report.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput
from fynsys_py.domain.reconciliation import reconciliation_difference, reconciliation_status
from fynsys_py.repositories.models import (
    Account,
    Adjustment,
    JournalEntry,
    JournalLine,
    Reconciliation,
)
from fynsys_py.services.posting import post_journal_entry
from fynsys_py.services.reconciliation import get_book_balance, recalculate_reconciliation


@dataclass(frozen=True)
class AdjustmentInput:
    """Input for ``create_adjustment``.

    ``offset_account_code`` is the account that receives the other side of the
    adjustment. ``investigation_notes`` must not be blank.
    """

    reconciliation_id: int
    offset_account_code: str
    investigation_notes: str


@dataclass(frozen=True)
class AdjustmentView:
    """One row of the adjustment list for a reconciliation (Requirement 5.8)."""

    adjustment_id: int
    journal_entry_id: int
    posting_date: date
    amount: Decimal
    offset_account_code: str
    offset_account_name: str
    investigation_notes: str
    status: str
    reversal_entry_id: int | None


def create_adjustment(session: Session, data: AdjustmentInput) -> Adjustment:
    """Post an adjustment that closes the reconciliation difference.

    The difference is recomputed from the journal before posting. A positive
    difference debits the asset account and credits the offset account. A
    negative difference does the reverse. The entry is dated on the
    reconciliation's ``as_of_date`` so that the book balance on that date
    includes it. After posting, the reconciliation is recalculated.

    Args:
        session: Open session. This function commits on success.
        data: Reconciliation id, offset account code, and investigation notes.

    Returns:
        The stored ``Adjustment`` row.

    Raises:
        DomainError: ``investigation_notes_required`` when the notes are blank.
        DomainError: ``reconciliation_not_found`` or ``account_not_found``.
        DomainError: ``reconciliation_already_closed`` when the difference is zero.
        DomainError: ``offset_account_same_as_reconciled`` when the offset account
            is the reconciled asset account.
        DomainError: ``reconciliation_requires_asset`` from the book balance step.
        DomainError: ``journal_entry_rejected`` or ``amount_precision_exceeded``
            from ``post_journal_entry``.
    """
    notes = (data.investigation_notes or "").strip()
    if not notes:
        raise DomainError(
            "investigation_notes_required",
            "Investigation notes are required to create an adjustment.",
        )

    reconciliation = session.get(Reconciliation, data.reconciliation_id, with_for_update=True)
    if reconciliation is None:
        raise DomainError(
            "reconciliation_not_found",
            f"Reconciliation {data.reconciliation_id} does not exist.",
            {"reconciliation_id": data.reconciliation_id},
        )

    asset = session.get(Account, reconciliation.account_id)
    book = get_book_balance(session, reconciliation.account_id, reconciliation.as_of_date)
    difference = reconciliation_difference(reconciliation.external_balance, book)
    if reconciliation_status(difference) == "reconciled":
        raise DomainError(
            "reconciliation_already_closed",
            "The reconciliation difference is zero, so no adjustment is needed.",
            {"reconciliation_id": reconciliation.id},
        )

    offset = session.scalar(select(Account).where(Account.code == data.offset_account_code))
    if offset is None:
        raise DomainError(
            "account_not_found",
            f"Account {data.offset_account_code} does not exist.",
            {"account_code": data.offset_account_code},
        )
    if offset.id == asset.id:
        raise DomainError(
            "offset_account_same_as_reconciled",
            "The offset account must differ from the reconciled account.",
            {"account_code": offset.code},
        )

    amount = abs(difference)
    if difference > 0:
        asset_side, offset_side = "debit", "credit"
    else:
        asset_side, offset_side = "credit", "debit"

    lines = [
        LineInput(account_code=asset.code, side=asset_side, amount=amount),
        LineInput(account_code=offset.code, side=offset_side, amount=amount),
    ]
    entry = post_journal_entry(
        session,
        reconciliation.as_of_date,
        f"Reconciliation adjustment (reconciliation {reconciliation.id})",
        lines,
    )

    try:
        adjustment = Adjustment(
            reconciliation_id=reconciliation.id,
            journal_entry_id=entry.id,
            offset_account_id=offset.id,
            amount=amount,
            investigation_notes=notes,
            status="posted",
        )
        session.add(adjustment)
        recalculate_reconciliation(session, reconciliation)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return adjustment


def cancel_adjustment(session: Session, adjustment_id: int) -> JournalEntry:
    """Cancel a posted adjustment by posting a Reversal of its journal entry.

    The reversal swaps the debit and credit of each original line, uses the
    original posting date, and links back to the original entry through
    ``reversal_of_id``. The adjustment row then changes to ``cancelled`` with
    ``reversal_entry_id`` set. No other column changes, which matches the
    database trigger. The reconciliation is recalculated afterwards.

    Args:
        session: Open session. This function commits.
        adjustment_id: Id of the adjustment to cancel.

    Returns:
        The Reversal ``JournalEntry``.

    Raises:
        DomainError: ``adjustment_not_found`` or ``adjustment_already_cancelled``.
    """
    adjustment = session.get(Adjustment, adjustment_id)
    if adjustment is None:
        raise DomainError(
            "adjustment_not_found",
            f"Adjustment {adjustment_id} does not exist.",
            {"adjustment_id": adjustment_id},
        )
    if adjustment.status != "posted":
        raise DomainError(
            "adjustment_already_cancelled",
            f"Adjustment {adjustment_id} is already {adjustment.status}.",
            {"adjustment_id": adjustment_id, "status": adjustment.status},
        )

    original = session.get(JournalEntry, adjustment.journal_entry_id)
    rows = session.execute(
        select(JournalLine.debit, JournalLine.credit, Account.code)
        .join(Account, JournalLine.account_id == Account.id)
        .where(JournalLine.entry_id == original.id)
        .order_by(JournalLine.id)
    ).all()
    reversal_lines: list[LineInput] = []
    for debit, credit, account_code in rows:
        if debit > 0:
            reversal_lines.append(LineInput(account_code=account_code, side="credit", amount=debit))
        else:
            reversal_lines.append(LineInput(account_code=account_code, side="debit", amount=credit))

    # Read every id before changing any row. Reading an expired attribute after a
    # change would autoflush a partial update, and the database rejects a
    # "cancelled" status without reversal_entry_id.
    original_id = original.id
    original_posting_date = original.posting_date
    reconciliation_id = adjustment.reconciliation_id

    reversal = post_journal_entry(
        session,
        original_posting_date,
        f"Reversal of adjustment {adjustment_id}",
        reversal_lines,
    )
    reversal_id = reversal.id

    try:
        reversal.reversal_of_id = original_id
        adjustment.status = "cancelled"
        adjustment.reversal_entry_id = reversal_id
        reconciliation = session.get(Reconciliation, reconciliation_id)
        recalculate_reconciliation(session, reconciliation)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return reversal


def list_adjustments(session: Session, reconciliation_id: int) -> list[AdjustmentView]:
    """Return every adjustment of a reconciliation, oldest first.

    Raises:
        DomainError: ``reconciliation_not_found``.
    """
    if session.get(Reconciliation, reconciliation_id) is None:
        raise DomainError(
            "reconciliation_not_found",
            f"Reconciliation {reconciliation_id} does not exist.",
            {"reconciliation_id": reconciliation_id},
        )

    rows = session.execute(
        select(
            Adjustment,
            JournalEntry.posting_date,
            Account.code,
            Account.name,
        )
        .join(JournalEntry, Adjustment.journal_entry_id == JournalEntry.id)
        .join(Account, Adjustment.offset_account_id == Account.id)
        .where(Adjustment.reconciliation_id == reconciliation_id)
        .order_by(JournalEntry.posting_date, Adjustment.id)
    ).all()

    return [
        AdjustmentView(
            adjustment_id=adjustment.id,
            journal_entry_id=adjustment.journal_entry_id,
            posting_date=posting_date,
            amount=adjustment.amount,
            offset_account_code=code,
            offset_account_name=name,
            investigation_notes=adjustment.investigation_notes,
            status=adjustment.status,
            reversal_entry_id=adjustment.reversal_entry_id,
        )
        for adjustment, posting_date, code, name in rows
    ]
