"""Reconciliation calculations (Requirement 4).

Pure functions. The service layer reads the journal lines from the database and
passes them in as ``LedgerLine`` values.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

ReconciliationStatus = Literal["reconciled", "unreconciled"]


@dataclass(frozen=True)
class LedgerLine:
    """One journal line with the posting date of its entry.

    ``posting_date`` comes from ``JournalEntry``, not from ``JournalLine``.
    """

    posting_date: date
    debit: Decimal
    credit: Decimal


def book_balance(lines: Iterable[LedgerLine], as_of: date) -> Decimal:
    """Return ``sum(debit) - sum(credit)`` for lines posted on or before ``as_of``.

    Asset accounts carry a debit balance, so a positive result is the normal case.
    An empty set of lines gives ``Decimal("0")``.
    """
    balance = Decimal("0")
    for line in lines:
        if line.posting_date <= as_of:
            balance += Decimal(line.debit) - Decimal(line.credit)
    return balance


def reconciliation_difference(external_balance: Decimal, book: Decimal) -> Decimal:
    """Return the external statement balance minus the book balance (Requirement 4.2)."""
    return Decimal(external_balance) - Decimal(book)


def reconciliation_status(difference: Decimal) -> ReconciliationStatus:
    """Return ``reconciled`` only when the difference is zero (Requirements 4.3, 4.4)."""
    return "reconciled" if Decimal(difference) == 0 else "unreconciled"
