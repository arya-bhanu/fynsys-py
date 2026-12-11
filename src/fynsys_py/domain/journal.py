"""Journal line input, classification resolution, and entry balance (Requirements 1.5, 2.1 to 2.6).

All amounts are ``Decimal``. No floats are used.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from fynsys_py.domain.accounts import CLASSIFIED_TYPES, AccountType, Classification
from fynsys_py.domain.errors import DomainError

Side = Literal["debit", "credit"]


@dataclass(frozen=True)
class Account:
    """The account fields that journal rules need.

    ``classification`` is the account default. ``allow_override`` permits a
    per-line Classification_Override (Requirement 1.5).
    """

    code: str
    account_type: AccountType
    classification: Classification | None
    allow_override: bool = False


@dataclass(frozen=True)
class LineInput:
    """One Journal_Line as submitted by the user, before posting."""

    account_code: str
    side: Side
    amount: Decimal
    classification_override: Classification | None = None
    override_reason: str | None = None


class UnbalancedEntryError(DomainError):
    """Total debit differs from total credit. ``difference`` is debit minus credit."""

    def __init__(self, difference: Decimal) -> None:
        super().__init__(
            "unbalanced_entry",
            f"Journal entry is not balanced. Difference (debit - credit): {difference}.",
            {"difference": str(difference)},
        )
        self.difference = difference


def resolve_line_classification(account: Account, line: LineInput) -> Classification | None:
    """Return the Classification that a journal line should carry.

    Without an override, the account Classification is used (Requirement 2.1).
    An override is accepted only when the account allows it (Requirement 2.3),
    the account type has a Classification at all, and the reason is not blank
    (Requirements 2.2 and 2.4).

    Raises:
        ValueError: ``line`` does not belong to ``account``.
        DomainError: ``override_not_allowed``, ``classification_not_allowed``,
            or ``override_reason_required``.
    """
    if line.account_code != account.code:
        raise ValueError(
            f"Line account {line.account_code} does not match account {account.code}."
        )

    if line.classification_override is None:
        return account.classification

    if not account.allow_override:
        raise DomainError(
            "override_not_allowed",
            f"Account {account.code} does not allow a classification override.",
            {"account_code": account.code},
        )

    if account.account_type not in CLASSIFIED_TYPES:
        raise DomainError(
            "classification_not_allowed",
            f"Account {account.code} of type {account.account_type.value} "
            "cannot have a classification.",
            {"account_code": account.code, "account_type": account.account_type.value},
        )

    reason = line.override_reason
    if reason is None or not reason.strip():
        raise DomainError(
            "override_reason_required",
            f"A reason is required to override the classification of account {account.code}.",
            {"account_code": account.code},
        )

    return line.classification_override


def check_entry_balanced(lines: Sequence[LineInput]) -> None:
    """Raise UnbalancedEntryError unless total debit equals total credit.

    Raises:
        UnbalancedEntryError: debit and credit totals differ. The error carries
            ``debit - credit``.
        ValueError: a line has a side other than ``debit`` or ``credit``.
    """
    debit_total = Decimal("0")
    credit_total = Decimal("0")

    for line in lines:
        if line.side == "debit":
            debit_total += line.amount
        elif line.side == "credit":
            credit_total += line.amount
        else:
            raise ValueError(f"Unknown journal line side: {line.side!r}.")

    difference = debit_total - credit_total
    if difference != 0:
        raise UnbalancedEntryError(difference)
