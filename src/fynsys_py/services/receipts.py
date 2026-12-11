"""Receipt attachment to a journal entry (Requirement 10.1, 10.5).

``attach_receipt`` validates the file and writes one ``Receipt`` row. It does not
commit. The caller owns the transaction, so the receipt row is saved together
with the journal entry and lines in the same commit. The caller must upload the
file to external storage first and pass the returned identifier here.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from fynsys_py.domain.journal import LineInput, check_entry_balanced
from fynsys_py.domain.receipts import sanitize_original_filename, validate_receipt
from fynsys_py.repositories.models import JournalEntry, Receipt
from fynsys_py.services.posting import post_journal_entry
from fynsys_py.services.receipt_storage import ReceiptStorage

logger = logging.getLogger(__name__)


def attach_receipt(
    session: Session,
    entry: JournalEntry,
    *,
    content: bytes,
    original_filename: str,
    external_id: str,
) -> Receipt:
    """Validate a receipt file and add its ``Receipt`` row to the session.

    Args:
        session: The caller's open session. Nothing is committed here. The row is
            flushed so constraint errors surface inside the caller's transaction.
        entry: The journal entry the receipt belongs to. It must already be in
            the session, so ``entry.id`` is set.
        content: Raw file bytes. Validated for size and magic-byte type.
        original_filename: Name as sent by the user. Only the base name is kept.
        external_id: Identifier returned by the external storage after upload.

    Returns:
        The pending ``Receipt`` row.

    Raises:
        DomainError: ``receipt_too_large`` or ``receipt_type_not_allowed``. Nothing
            is added to the session in that case.
    """
    file_format = validate_receipt(content)

    receipt = Receipt(
        journal_entry_id=entry.id,
        external_id=external_id,
        file_format=file_format,
        file_bytes=len(content),
        original_filename=sanitize_original_filename(original_filename),
    )
    session.add(receipt)
    session.flush()
    return receipt


@dataclass(frozen=True)
class ReceiptUpload:
    """A receipt file as sent by the user, before it is stored."""

    content: bytes
    original_filename: str


def post_entry_with_receipt(
    session: Session,
    *,
    posting_date: date | None,
    description: str,
    lines: Sequence[LineInput],
    receipt: ReceiptUpload | None,
    storage: ReceiptStorage,
) -> JournalEntry:
    """Post a journal entry and, when given, store and attach its receipt.

    The order is:
    1. Check the receipt type and size, and that the lines balance. Nothing is
       uploaded if either check fails.
    2. Upload the receipt to external storage, outside the database transaction.
    3. Write the entry, its lines, and the ``receipt`` row in one transaction.
    4. If any step after the upload fails, destroy the uploaded file and re-raise
       the original error. If the destroy also fails, that failure is logged and
       the original error still propagates.

    Args:
        session: Open SQLAlchemy session. Commits on success, rolls back on failure.
        posting_date: Date of the entry. Defaults to the system date.
        description: Free text describing the entry.
        lines: Two or more lines that each select an account by code.
        receipt: The receipt file, or ``None`` to post the entry without one.
        storage: External storage for the file. Tests pass a fake.

    Returns:
        The stored ``JournalEntry``.

    Raises:
        DomainError: ``receipt_too_large``, ``receipt_type_not_allowed``, or
            ``receipt_storage_unavailable`` before any write, or any error that
            ``post_journal_entry`` raises.
        UnbalancedEntryError: the lines do not balance. Nothing is uploaded.
    """
    if receipt is None:
        return post_journal_entry(session, posting_date, description, lines)

    validate_receipt(receipt.content)
    check_entry_balanced(lines)

    external_id = storage.upload(receipt.content)

    def attach(entry: JournalEntry) -> None:
        attach_receipt(
            session,
            entry,
            content=receipt.content,
            original_filename=receipt.original_filename,
            external_id=external_id,
        )

    try:
        return post_journal_entry(
            session, posting_date, description, lines, after_write=attach
        )
    except BaseException:
        _destroy_quietly(storage, external_id)
        raise


def _destroy_quietly(storage: ReceiptStorage, external_id: str) -> None:
    """Remove an uploaded file after a failed posting. Never masks the original error."""
    try:
        storage.destroy(external_id)
    except Exception:
        logger.exception("Could not destroy orphaned receipt asset %s", external_id)
