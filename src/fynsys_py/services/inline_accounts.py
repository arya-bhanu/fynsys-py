"""Inline account creation from the journal form (Requirements 11.1 to 11.7).

Flow:
1. ``propose_account`` returns the lowest unused code in the Account_Code_Range
   of the chosen Account_Type. It writes nothing.
2. ``post_with_new_accounts`` creates the confirmed accounts and posts the
   Journal_Entry in one transaction.

Account validation is not repeated here. ``create_account`` checks it, and
``post_journal_entry`` checks the entry. Both functions call ``session.commit()``
themselves, so ``post_with_new_accounts`` runs them on a child session that
joins an outer transaction as a savepoint. Each inner commit only releases a
savepoint. The outer transaction commits once, or rolls back on any error.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import CLASSIFIED_TYPES, AccountType, Classification
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput
from fynsys_py.repositories.models import Account, JournalEntry
from fynsys_py.services.accounts import create_account
from fynsys_py.services.posting import post_journal_entry

# Default Account_Code_Range per Account_Type (Requirement 11.2). Bounds are inclusive.
ACCOUNT_CODE_RANGES: dict[AccountType, tuple[int, int]] = {
    AccountType.ASSET: (1000, 1999),
    AccountType.LIABILITY: (2000, 2999),
    AccountType.EQUITY: (3000, 3999),
    AccountType.REVENUE: (4000, 4999),
    AccountType.EXPENSE: (5000, 5999),
}


@dataclass(frozen=True)
class ProposedAccount:
    """A new account waiting for confirmation.

    ``classification`` is set by the user at confirmation. It is required for
    Asset and Liability (Requirement 11.6) and must stay None for other types.
    """

    name: str
    account_type: AccountType
    proposed_code: str
    classification: Classification | None = None

    @property
    def requires_classification(self) -> bool:
        return self.account_type in CLASSIFIED_TYPES


class NewAccountNotConfirmed(DomainError):
    """The posting includes new accounts that the user did not confirm (Requirement 11.4)."""

    def __init__(self) -> None:
        super().__init__(
            "new_account_not_confirmed",
            "New accounts must be confirmed before the journal entry is posted.",
        )


class ProposedCodeTaken(DomainError):
    """The proposed code was taken before confirmation (Requirement 11.7).

    ``new_proposal`` holds a fresh proposal with the next unused code.
    """

    def __init__(self, new_proposal: ProposedAccount) -> None:
        super().__init__(
            "proposed_code_taken",
            f"Proposed code {new_proposal.proposed_code} is not available anymore. "
            "Use the new proposal.",
            {"new_proposal": proposal_details(new_proposal)},
        )
        self.new_proposal = new_proposal


class _StaleProposal(Exception):
    """Internal signal: create_account reported a code duplicate for this proposal."""

    def __init__(self, proposal: ProposedAccount) -> None:
        super().__init__(proposal.proposed_code)
        self.proposal = proposal


def proposal_details(proposal: ProposedAccount) -> dict[str, Any]:
    """Return the JSON-ready fields of a proposal for error details and API responses."""
    return {
        "name": proposal.name,
        "account_type": proposal.account_type.value,
        "proposed_code": proposal.proposed_code,
        "classification": (
            proposal.classification.value if proposal.classification is not None else None
        ),
        "requires_classification": proposal.requires_classification,
    }


def find_similar_account(session: Session, name: str) -> Account | None:
    """Return the existing account whose name matches ``name``, ignoring case and surrounding spaces.

    Requirement 11.5.
    """
    normalized = name.strip().lower()
    if not normalized:
        return None
    return session.scalar(
        select(Account)
        .where(func.lower(func.trim(Account.name)) == normalized)
        .order_by(Account.id)
        .limit(1)
    )


def propose_account(
    session: Session,
    name: str,
    account_type: AccountType | str,
) -> ProposedAccount:
    """Propose the next unused code in the range of ``account_type``.

    Requirement 11.2. Reads the existing codes and writes nothing.

    Raises:
        DomainError: ``invalid_account_type`` for an unknown type, or
            ``code_range_exhausted`` when every code in the range is used.
    """
    try:
        account_type = AccountType(account_type)
    except ValueError:
        raise DomainError(
            "invalid_account_type",
            f"Unknown account type: {account_type!r}.",
        ) from None

    low, high = ACCOUNT_CODE_RANGES[account_type]
    used_codes = set(session.scalars(select(Account.code)).all())
    for number in range(low, high + 1):
        code = str(number)
        if code not in used_codes:
            return ProposedAccount(
                name=name.strip(),
                account_type=account_type,
                proposed_code=code,
            )

    raise DomainError(
        "code_range_exhausted",
        f"No unused code is left in the range {low}-{high} for {account_type.value}.",
        {"account_type": account_type.value, "range": [low, high]},
    )


def post_with_new_accounts(
    session: Session,
    posting_date: date | None,
    description: str,
    lines: Sequence[LineInput],
    new_accounts: Sequence[ProposedAccount],
    confirmed: bool,
) -> JournalEntry:
    """Create the confirmed accounts and post the entry in one transaction.

    Each line refers to a new account by its proposed code. If a new account's
    name matches an existing account (Requirement 11.5), no account is created.
    The line uses the existing account code instead.

    Args:
        session: Open SQLAlchemy session. Commits on success and rolls back
            everything on failure.
        posting_date: Date of the entry. Defaults to the system date.
        description: Free text for the entry.
        lines: Journal lines. Each line's ``account_code`` is an existing code
            or a proposed code from ``new_accounts``.
        new_accounts: Proposals the user confirmed. Each proposal's
            ``classification`` is set when its type is Asset or Liability.
        confirmed: Must be True when ``new_accounts`` is not empty.

    Returns:
        The posted ``JournalEntry``.

    Raises:
        NewAccountNotConfirmed: ``new_accounts`` is not empty and ``confirmed``
            is False. Nothing is written.
        ProposedCodeTaken: a proposed code was used before confirmation. Nothing
            is written, and ``new_proposal`` holds the next unused code.
        DomainError: any error from ``create_account`` (for example
            ``classification_required``) or ``post_journal_entry``
            (for example ``unbalanced_entry``). Nothing is written.
    """
    if new_accounts and not confirmed:
        raise NewAccountNotConfirmed()

    try:
        with _single_transaction(session) as work:
            return _create_accounts_and_post(
                work, posting_date, description, lines, new_accounts
            )
    except _StaleProposal as stale:
        fresh = propose_account(session, stale.proposal.name, stale.proposal.account_type)
        raise ProposedCodeTaken(fresh) from None


def _create_accounts_and_post(
    work: Session,
    posting_date: date | None,
    description: str,
    lines: Sequence[LineInput],
    new_accounts: Sequence[ProposedAccount],
) -> JournalEntry:
    code_map: dict[str, str] = {}

    for proposal in new_accounts:
        existing = find_similar_account(work, proposal.name)
        if existing is not None:
            code_map[proposal.proposed_code] = existing.code
            continue

        try:
            create_account(
                work,
                code=proposal.proposed_code,
                name=proposal.name,
                account_type=proposal.account_type,
                classification=proposal.classification,
            )
        except DomainError as exc:
            if exc.code == "account_code_exists":
                raise _StaleProposal(proposal) from exc
            raise

    remapped = [
        replace(line, account_code=code_map.get(line.account_code, line.account_code))
        for line in lines
    ]
    return post_journal_entry(work, posting_date, description, remapped)


@contextmanager
def _single_transaction(session: Session) -> Iterator[Session]:
    """Yield a child session whose work commits or rolls back with the outer session.

    The child joins the outer transaction through a savepoint, so the child's
    ``commit()`` only releases that savepoint. The outer session commits once
    after the block succeeds. On any exception, the outer transaction is rolled
    back, which also undoes savepoints that inner commits already released.
    """
    connection = session.connection()
    work = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )
    try:
        yield work
        work.commit()
        session.commit()
    except BaseException:
        work.rollback()
        session.rollback()
        raise
    finally:
        work.close()
