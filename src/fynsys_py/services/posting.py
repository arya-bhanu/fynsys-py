"""Journal posting service (Requirements 2.1, 2.5, 2.6, 3.1, and 3.4).

Every rule is checked before the first write. The entry and all of its lines
are written in one transaction, so a failure leaves no partial entry.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import AccountType, Classification
from fynsys_py.domain.currency import to_foreign_amount
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import Account as DomainAccount
from fynsys_py.domain.journal import (
    LineInput,
    check_entry_balanced,
    resolve_line_classification,
)
from fynsys_py.repositories.models import Account, JournalEntry, JournalLine
from fynsys_py.services.currency import get_exchange_rate

MIN_LINES = 2
MAX_IDR_SCALE = 2  # IDR amounts are stored as NUMERIC(18,2).
BASE_CURRENCY = "IDR"


def post_journal_entry(
    session: Session,
    posting_date: date | None,
    description: str,
    lines: Sequence[LineInput],
    after_write: Callable[[JournalEntry], None] | None = None,
) -> JournalEntry:
    """Post one balanced journal entry.

    Each line's classification is copied from its account, unless a permitted
    override with a reason is given. The copied value is stored on the line.

    Args:
        session: Open SQLAlchemy session. The function commits on success and
            rolls back on failure.
        posting_date: Date of the entry. Defaults to the system date.
        description: Free text describing the entry.
        lines: Two or more lines that each select an account by code.
        after_write: Optional callback run after the entry and its lines are
            flushed, before the commit. It can add rows that must be saved in the
            same transaction, such as a receipt. If it raises, the whole
            transaction is rolled back and the error is re-raised.

    Returns:
        The stored ``JournalEntry``. Its lines are stored in the same transaction.

    Raises:
        DomainError: ``entry_requires_two_lines``, ``amount_must_be_positive``,
            ``amount_precision_exceeded``, ``account_not_found``,
            ``override_not_allowed``, ``override_reason_required``,
            ``classification_not_allowed``, ``journal_entry_rejected``, or
            ``foreign_amount_missing``.
        MissingRateError: a line is on a foreign currency account and no
            Exchange_Rate exists for that currency on the posting date.
            Nothing is written.
        UnbalancedEntryError: total debit differs from total credit.
    """
    if posting_date is None:
        posting_date = date.today()

    if len(lines) < MIN_LINES:
        raise DomainError(
            "entry_requires_two_lines",
            f"A journal entry needs at least {MIN_LINES} lines.",
            {"line_count": len(lines)},
        )

    for line in lines:
        _check_amount(line)

    check_entry_balanced(lines)

    accounts = _load_accounts(session, {line.account_code for line in lines})

    resolved: list[tuple[LineInput, Account, Classification | None]] = []
    for line in lines:
        row = accounts[line.account_code]
        domain_account = _to_domain_account(row)
        classification = resolve_line_classification(domain_account, line)
        resolved.append((line, row, classification))

    # Rate lookups happen here, before any write, so a missing rate rejects the whole entry.
    journal_lines = []
    for line, row, classification in resolved:
        foreign_amount, exchange_rate = _foreign_values(session, line, row, posting_date)
        journal_line = _build_line(line, row, classification, foreign_amount, exchange_rate)
        _check_foreign_fields(row, journal_line)
        journal_lines.append(journal_line)

    entry = JournalEntry(posting_date=posting_date, description=description)

    try:
        # Savepoint: the entry and its lines are written together or not at all.
        with session.begin_nested():
            session.add(entry)
            session.flush()
            for journal_line in journal_lines:
                journal_line.entry_id = entry.id
            session.add_all(journal_lines)
    except IntegrityError as exc:
        session.rollback()
        raise DomainError(
            "journal_entry_rejected",
            "The database rejected the journal entry.",
        ) from exc
    except Exception:
        session.rollback()
        raise

    try:
        if after_write is not None:
            after_write(entry)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return entry


def _check_amount(line: LineInput) -> None:
    amount = line.amount
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise DomainError(
            "amount_must_be_positive",
            f"Amount on account {line.account_code} must be greater than zero.",
            {"account_code": line.account_code, "amount": str(amount)},
        )
    # Rounding to the stored scale could break the balance, so reject extra decimals.
    if amount.as_tuple().exponent < -MAX_IDR_SCALE:
        raise DomainError(
            "amount_precision_exceeded",
            f"Amount on account {line.account_code} has more than {MAX_IDR_SCALE} decimal places.",
            {"account_code": line.account_code, "amount": str(amount)},
        )


def _load_accounts(session: Session, codes: set[str]) -> dict[str, Account]:
    rows = session.scalars(select(Account).where(Account.code.in_(codes))).all()
    by_code = {row.code: row for row in rows}
    missing = sorted(codes - by_code.keys())
    if missing:
        raise DomainError(
            "account_not_found",
            f"Account(s) not found: {', '.join(missing)}.",
            {"account_codes": missing},
        )
    return by_code


def _to_domain_account(row: Account) -> DomainAccount:
    return DomainAccount(
        code=row.code,
        account_type=AccountType(row.account_type),
        classification=Classification(row.classification) if row.classification else None,
        allow_override=row.allow_override,
    )


def _foreign_values(
    session: Session,
    line: LineInput,
    row: Account,
    posting_date: date,
) -> tuple[Decimal | None, Decimal | None]:
    """Return ``(foreign_amount, exchange_rate)`` for a line.

    Lines on IDR accounts return ``(None, None)``. For a foreign currency account,
    the rate is the one stored for ``posting_date``, and ``foreign_amount`` is the
    IDR amount divided by that rate (Requirement 7.6). It is signed like the line:
    positive for a debit and negative for a credit, so that a sum over lines gives
    the foreign balance (design, Requirement 8).

    Raises:
        MissingRateError: no rate is stored for the currency on ``posting_date``
            (Requirement 7.7).
    """
    if row.currency == BASE_CURRENCY:
        return None, None

    rate = get_exchange_rate(session, row.currency, posting_date)
    foreign_amount = to_foreign_amount(line.amount, rate)
    if line.side == "credit":
        foreign_amount = -foreign_amount
    return foreign_amount, rate


def _check_foreign_fields(row: Account, journal_line: JournalLine) -> None:
    """Enforce the foreign pair rule in the service layer.

    The database cannot see the account currency from a journal line, so a line on
    a foreign currency account must carry both ``foreign_amount`` and
    ``exchange_rate``, and an IDR line must carry neither.

    Raises:
        DomainError: ``foreign_amount_missing`` when the pair does not match the currency.
    """
    is_foreign = row.currency != BASE_CURRENCY
    has_pair = journal_line.foreign_amount is not None and journal_line.exchange_rate is not None
    no_pair = journal_line.foreign_amount is None and journal_line.exchange_rate is None
    if (is_foreign and not has_pair) or (not is_foreign and not no_pair):
        raise DomainError(
            "foreign_amount_missing",
            f"Journal line on account {row.code} does not match its currency {row.currency}.",
            {"account_code": row.code, "currency": row.currency},
        )


def _build_line(
    line: LineInput,
    row: Account,
    classification: Classification | None,
    foreign_amount: Decimal | None,
    exchange_rate: Decimal | None,
) -> JournalLine:
    has_override = line.classification_override is not None
    return JournalLine(
        account_id=row.id,
        debit=line.amount if line.side == "debit" else Decimal("0"),
        credit=line.amount if line.side == "credit" else Decimal("0"),
        foreign_amount=foreign_amount,
        exchange_rate=exchange_rate,
        classification=classification.value if classification is not None else None,
        override_reason=line.override_reason.strip() if has_override else None,
    )
