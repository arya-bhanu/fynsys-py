"""Unit tests for the pure reconciliation calculations (Requirements 4.1-4.4)."""

from datetime import date
from decimal import Decimal

from fynsys_py.domain.reconciliation import (
    LedgerLine,
    book_balance,
    reconciliation_difference,
    reconciliation_status,
)


def line(posted: date, debit: str = "0", credit: str = "0") -> LedgerLine:
    return LedgerLine(posting_date=posted, debit=Decimal(debit), credit=Decimal(credit))


def test_book_balance_is_debit_minus_credit() -> None:
    lines = [
        line(date(2026, 1, 5), debit="1000.00"),
        line(date(2026, 1, 9), credit="250.50"),
    ]

    assert book_balance(lines, date(2026, 1, 31)) == Decimal("749.50")


def test_book_balance_includes_lines_on_the_as_of_date() -> None:
    lines = [line(date(2026, 3, 1), debit="500.00")]

    assert book_balance(lines, date(2026, 3, 1)) == Decimal("500.00")


def test_book_balance_excludes_lines_after_the_as_of_date() -> None:
    lines = [
        line(date(2026, 3, 1), debit="500.00"),
        line(date(2026, 3, 2), debit="900.00"),
    ]

    assert book_balance(lines, date(2026, 3, 1)) == Decimal("500.00")


def test_book_balance_of_no_lines_is_zero() -> None:
    result = book_balance([], date(2026, 3, 1))

    assert result == Decimal("0")
    assert isinstance(result, Decimal)


def test_book_balance_can_be_negative() -> None:
    lines = [line(date(2026, 1, 1), credit="75.00")]

    assert book_balance(lines, date(2026, 1, 1)) == Decimal("-75.00")


def test_book_balance_keeps_cents_exact() -> None:
    # Float arithmetic gives 0.30000000000000004 for these values.
    lines = [line(date(2026, 1, 1), debit="0.10"), line(date(2026, 1, 2), debit="0.20")]

    assert book_balance(lines, date(2026, 1, 2)) == Decimal("0.30")


def test_difference_is_external_minus_book() -> None:
    assert reconciliation_difference(Decimal("1000.00"), Decimal("1250.00")) == Decimal("-250.00")
    assert reconciliation_difference(Decimal("1250.00"), Decimal("1000.00")) == Decimal("250.00")


def test_zero_difference_is_reconciled() -> None:
    assert reconciliation_status(Decimal("0.00")) == "reconciled"


def test_non_zero_difference_is_unreconciled() -> None:
    assert reconciliation_status(Decimal("0.01")) == "unreconciled"
    assert reconciliation_status(Decimal("-0.01")) == "unreconciled"
