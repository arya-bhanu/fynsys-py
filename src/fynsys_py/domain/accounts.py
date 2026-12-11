"""Account types, classifications, and new-account validation (Requirement 1)."""

from __future__ import annotations

from enum import StrEnum

from fynsys_py.domain.errors import DomainError


class AccountType(StrEnum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    REVENUE = "revenue"
    EXPENSE = "expense"


class Classification(StrEnum):
    CURRENT = "current"
    NON_CURRENT = "non_current"


# Account types that must carry a Classification (Requirement 1.2).
CLASSIFIED_TYPES: frozenset[AccountType] = frozenset({AccountType.ASSET, AccountType.LIABILITY})


def validate_new_account(
    code: str,
    account_type: AccountType,
    classification: Classification | None,
    allow_override: bool,
) -> None:
    """Check that the classification presence matches the account type.

    Asset and Liability require a Classification (Requirement 1.2).
    Equity, Revenue, and Expense reject a Classification (Requirement 1.3).
    Duplicate codes are rejected by the database unique constraint, not here.

    Raises:
        DomainError: ``classification_required`` or ``classification_not_allowed``.
    """
    account_type = AccountType(account_type)

    if account_type in CLASSIFIED_TYPES:
        if classification is None:
            raise DomainError(
                "classification_required",
                f"Account {code} of type {account_type.value} requires a classification.",
                {"code": code, "account_type": account_type.value},
            )
        return

    if classification is not None:
        raise DomainError(
            "classification_not_allowed",
            f"Account {code} of type {account_type.value} cannot have a classification.",
            {"code": code, "account_type": account_type.value},
        )
