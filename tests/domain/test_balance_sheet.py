"""Unit tests for build_balance_sheet (Requirements 6.1 to 6.5)."""

from datetime import date
from decimal import Decimal

import pytest

from fynsys_py.domain.accounts import AccountType, Classification
from fynsys_py.domain.balance_sheet import LineBalance, build_balance_sheet
from fynsys_py.domain.errors import DomainError

AS_OF = date(2026, 1, 31)
D = Decimal


def _line(
    account_type: AccountType,
    debit: str = "0",
    credit: str = "0",
    classification: Classification | None = None,
) -> LineBalance:
    return LineBalance(
        account_type=account_type,
        classification=classification,
        debit=D(debit),
        credit=D(credit),
    )


def test_assets_are_grouped_by_line_classification():
    lines = [
        _line(AccountType.ASSET, debit="100", classification=Classification.CURRENT),
        _line(AccountType.ASSET, credit="30", classification=Classification.CURRENT),
        _line(AccountType.ASSET, debit="500", classification=Classification.NON_CURRENT),
    ]

    sheet = build_balance_sheet(AS_OF, lines)

    assert sheet.current_assets == D("70")
    assert sheet.non_current_assets == D("500")
    assert sheet.total_assets == D("570")


def test_liabilities_are_grouped_by_line_classification_and_shown_positive():
    lines = [
        _line(AccountType.LIABILITY, credit="200", classification=Classification.CURRENT),
        _line(AccountType.LIABILITY, credit="50", classification=Classification.NON_CURRENT),
        _line(AccountType.LIABILITY, debit="10", classification=Classification.NON_CURRENT),
    ]

    sheet = build_balance_sheet(AS_OF, lines)

    assert sheet.current_liabilities == D("200")
    assert sheet.non_current_liabilities == D("40")
    assert sheet.total_liabilities == D("240")


def test_equity_includes_period_result_from_revenue_minus_expense():
    # Revenue: credit 300, debit 50 -> 250. Expense: debit 120, credit 20 -> 100.
    # Period result = 250 - 100 = 150.
    lines = [
        _line(AccountType.EQUITY, credit="1000"),
        _line(AccountType.REVENUE, credit="300"),
        _line(AccountType.REVENUE, debit="50"),
        _line(AccountType.EXPENSE, debit="120"),
        _line(AccountType.EXPENSE, credit="20"),
        _line(AccountType.ASSET, debit="1150", classification=Classification.CURRENT),
    ]

    sheet = build_balance_sheet(AS_OF, lines)

    assert sheet.equity_capital == D("1000")
    assert sheet.period_result == D("150")
    assert sheet.total_equity == D("1150")
    assert sheet.is_balanced is True
    assert sheet.imbalance == D("0")


def test_unbalanced_books_report_the_imbalance():
    lines = [
        _line(AccountType.ASSET, debit="100", classification=Classification.CURRENT),
        _line(AccountType.EQUITY, credit="90"),
    ]

    sheet = build_balance_sheet(AS_OF, lines)

    assert sheet.is_balanced is False
    assert sheet.imbalance == D("10")


def test_imbalance_is_negative_when_liabilities_and_equity_exceed_assets():
    lines = [
        _line(AccountType.ASSET, debit="90", classification=Classification.NON_CURRENT),
        _line(AccountType.EQUITY, credit="100"),
    ]

    sheet = build_balance_sheet(AS_OF, lines)

    assert sheet.is_balanced is False
    assert sheet.imbalance == D("-10")


def test_decimal_sums_are_exact():
    # Float arithmetic would give 0.30000000000000004 for this sum.
    lines = [
        _line(AccountType.ASSET, debit="0.10", classification=Classification.CURRENT),
        _line(AccountType.ASSET, debit="0.10", classification=Classification.CURRENT),
        _line(AccountType.ASSET, debit="0.10", classification=Classification.CURRENT),
        _line(AccountType.EQUITY, credit="0.30"),
    ]

    sheet = build_balance_sheet(AS_OF, lines)

    assert sheet.current_assets == D("0.30")
    assert sheet.is_balanced is True


def test_no_lines_gives_zero_balanced_sheet():
    sheet = build_balance_sheet(AS_OF, [])

    assert sheet.total_assets == D("0")
    assert sheet.total_liabilities == D("0")
    assert sheet.total_equity == D("0")
    assert sheet.is_balanced is True
    assert sheet.as_of == AS_OF


@pytest.mark.parametrize("account_type", [AccountType.ASSET, AccountType.LIABILITY])
def test_asset_or_liability_line_without_classification_is_rejected(account_type):
    lines = [_line(account_type, debit="10", classification=None)]

    with pytest.raises(DomainError) as excinfo:
        build_balance_sheet(AS_OF, lines)

    assert excinfo.value.code == "classification_required"
