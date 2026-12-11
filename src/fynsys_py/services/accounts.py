"""Chart of Accounts service: account creation (Requirements 1.1 to 1.4, 13.1).

The write runs in one database transaction. A rejected account leaves no row
behind, and a duplicate code keeps the existing account unchanged.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import AccountType, Classification, validate_new_account
from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Account


def create_account(
    session: Session,
    code: str,
    name: str,
    account_type: AccountType | str,
    classification: Classification | str | None = None,
    *,
    allow_override: bool = False,
    currency: str = "IDR",
    is_cash: bool = False,
    is_investment: bool = False,
) -> Account:
    """Create one account in the Chart of Accounts.

    Args:
        session: Open SQLAlchemy session. The function commits on success and
            rolls back on failure.
        code: Unique account code. Surrounding spaces are removed.
        name: Account name. Surrounding spaces are removed.
        account_type: One of the five account types.
        classification: Required for Asset and Liability, forbidden otherwise.
        allow_override: Whether journal lines may override the classification.
        currency: ISO 4217 code. Defaults to IDR.
        is_cash: Marks the account as a cash account. Asset only.
        is_investment: Marks the account as an investment account. Asset only.

    Returns:
        The stored ``Account`` row.

    Raises:
        DomainError: ``account_code_required``, ``account_name_required``,
            ``invalid_account_type``, ``invalid_classification``,
            ``classification_required``, ``classification_not_allowed``,
            ``invalid_currency``, ``flag_requires_asset``, or
            ``account_code_exists`` (existing account left unchanged).
    """
    code = code.strip()
    name = name.strip()
    if not code:
        raise DomainError("account_code_required", "Account code must not be blank.")
    if not name:
        raise DomainError(
            "account_name_required",
            f"Account {code} needs a name.",
            {"code": code},
        )

    try:
        account_type = AccountType(account_type)
    except ValueError:
        raise DomainError(
            "invalid_account_type",
            f"Unknown account type: {account_type!r}.",
            {"code": code},
        ) from None

    if classification is not None:
        try:
            classification = Classification(classification)
        except ValueError:
            raise DomainError(
                "invalid_classification",
                f"Unknown classification: {classification!r}.",
                {"code": code},
            ) from None

    validate_new_account(code, account_type, classification, allow_override)

    currency = currency.strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise DomainError(
            "invalid_currency",
            f"Currency must be a 3-letter ISO 4217 code, got {currency!r}.",
            {"code": code, "currency": currency},
        )

    if (is_cash or is_investment) and account_type is not AccountType.ASSET:
        raise DomainError(
            "flag_requires_asset",
            f"Account {code} of type {account_type.value} cannot be a cash or investment account.",
            {"code": code, "account_type": account_type.value},
        )

    existing = _find_by_code(session, code)
    if existing is not None:
        raise _duplicate_error(code, existing)

    row = Account(
        code=code,
        name=name,
        account_type=account_type.value,
        classification=classification.value if classification is not None else None,
        allow_override=allow_override,
        currency=currency,
        is_cash=is_cash,
        is_investment=is_investment,
    )
    try:
        # Savepoint: a failed insert rolls back only this write.
        with session.begin_nested():
            session.add(row)
    except IntegrityError as exc:
        session.rollback()
        existing = _find_by_code(session, code)
        if existing is None:
            raise DomainError(
                "account_rejected",
                f"Account {code} was rejected by the database.",
                {"code": code},
            ) from exc
        raise _duplicate_error(code, existing) from exc

    try:
        session.commit()
    except Exception:
        session.rollback()
        raise
    return row


def _find_by_code(session: Session, code: str) -> Account | None:
    return session.scalar(select(Account).where(Account.code == code))


def _duplicate_error(code: str, existing: Account) -> DomainError:
    return DomainError(
        "account_code_exists",
        f"Account code {code} already exists.",
        {"code": code, "existing_name": existing.name},
    )
