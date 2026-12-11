"""Journal entry endpoints: post from the form, with optional receipt and new accounts (Requirements 2, 3, 10, 11)."""

import json

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import ValidationError

from fynsys_py.api.deps import LinkBuilderDep, SessionDep, StorageDep
from fynsys_py.api.schemas import EntryIn, JournalEntryOut
from fynsys_py.api.serializers import entry_out
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.receipts import MAX_RECEIPT_BYTES
from fynsys_py.repositories.models import JournalEntry
from fynsys_py.services.inline_accounts import (
    ProposedAccount,
    ProposedCodeTaken,
    post_with_new_accounts,
)
from fynsys_py.services.journal_form import (
    JournalFormError,
    parse_description,
    parse_journal_lines,
    parse_posting_date,
)
from fynsys_py.services.receipts import ReceiptUpload, post_entry_with_receipt

router = APIRouter(tags=["postings"])


@router.post("/journal-entries", status_code=201, response_model=JournalEntryOut)
def post_journal_entry_endpoint(
    session: SessionDep,
    storage: StorageDep,
    links: LinkBuilderDep,
    entry: str = Form(...),
    receipt: UploadFile | None = File(default=None),
) -> JournalEntryOut:
    """Post a balanced entry. The ``entry`` part is JSON, and ``receipt`` is an optional JPG, PNG, or PDF file.

    Sends 201 with the posted entry. Sends 409 with ``new_account_not_confirmed`` or
    ``proposed_code_taken`` when a new account needs confirmation. Sends 503 with
    ``receipt_storage_unavailable`` when the receipt cannot be stored, and nothing is posted.
    """
    envelope = _parse_envelope(entry)
    posting_date = parse_posting_date(envelope.posting_date)
    description = parse_description(envelope.description)
    lines = parse_journal_lines(envelope.lines)

    if envelope.new_accounts:
        if receipt is not None:
            # The services cannot upload a receipt inside the new-account transaction yet.
            # Rejecting here keeps the receipt from being dropped without notice.
            raise DomainError(
                "receipt_with_new_accounts_unsupported",
                "A receipt cannot be attached in the same post as new accounts. "
                "Post the new accounts first, or post without the receipt.",
            )
        proposals = [
            ProposedAccount(
                name=item.account_name,
                account_type=item.account_type,
                proposed_code=item.proposed_gl,
                classification=item.classification,
            )
            for item in envelope.new_accounts
        ]
        confirmed = all(item.confirmed for item in envelope.new_accounts)
        try:
            posted: JournalEntry = post_with_new_accounts(
                session, posting_date, description, lines, proposals, confirmed
            )
        except ProposedCodeTaken as exc:
            raise _taken_code_error(exc) from None
    else:
        posted = post_entry_with_receipt(
            session,
            posting_date=posting_date,
            description=description,
            lines=lines,
            receipt=_read_receipt(receipt),
            storage=storage,
        )
    return entry_out(session, posted, links)


@router.get("/journal-entries/{entry_id}", response_model=JournalEntryOut)
def get_journal_entry_endpoint(
    entry_id: int, session: SessionDep, links: LinkBuilderDep
) -> JournalEntryOut:
    """Read one posted entry, including its receipt link when one is attached (Requirement 10.8)."""
    entry = session.get(JournalEntry, entry_id)
    if entry is None:
        raise DomainError(
            "journal_entry_not_found",
            f"Journal entry {entry_id} was not found.",
            {"id": entry_id},
        )
    return entry_out(session, entry, links)


def _parse_envelope(raw: str) -> EntryIn:
    """Decode the ``entry`` part and check its outer shape. Field rules come from the form parser."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise JournalFormError(
            [{"line": None, "field": "entry", "message": "Entry must be valid JSON."}]
        ) from None
    if not isinstance(data, dict):
        raise JournalFormError(
            [{"line": None, "field": "entry", "message": "Entry must be a JSON object."}]
        )
    try:
        return EntryIn.model_validate(data)
    except ValidationError as exc:
        errors = [
            {
                "line": None,
                "field": ".".join(str(part) for part in err["loc"]) or "entry",
                "message": err["msg"],
            }
            for err in exc.errors()
        ]
        raise JournalFormError(errors) from None


def _taken_code_error(exc: ProposedCodeTaken) -> DomainError:
    """Reshape the fresh proposal into the design's ``AccountRef`` form (Requirement 11.7)."""
    proposal = exc.new_proposal
    return DomainError(
        exc.code,
        exc.message,
        {
            "new_proposal": {
                "account": {"gl": proposal.proposed_code, "account_name": proposal.name},
                "account_type": proposal.account_type.value,
                "classification": (
                    proposal.classification.value
                    if proposal.classification is not None
                    else None
                ),
                "requires_classification": proposal.requires_classification,
            }
        },
    )


def _read_receipt(upload: UploadFile | None) -> ReceiptUpload | None:
    """Read at most one byte past the 5 MB limit, so a large upload is not loaded into memory.

    An oversized file is still rejected as ``receipt_too_large``. Its reported
    ``file_bytes`` is capped at the limit plus one byte.
    """
    if upload is None:
        return None
    content = upload.file.read(MAX_RECEIPT_BYTES + 1)
    return ReceiptUpload(content=content, original_filename=upload.filename or "receipt")
