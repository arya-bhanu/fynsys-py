from datetime import date
from decimal import Decimal

import pytest

from fynsys_py.domain.accounts import AccountType
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.period_summary import PeriodLine, build_period_summary, validate_period

START = date(2026, 1, 1)
END = date(2026, 1, 31)


def _line(code: str, name: str, account_type: AccountType, debit: str = "0", credit: str = "0") -> PeriodLine:
    return PeriodLine(
        account_code=code,
        account_name=name,
        account_type=account_type,
        debit=Decimal(debit),
        credit=Decimal(credit),
    )


def test_expense_total_is_debit_minus_credit():
    lines = [
        _line("5103", "Makan", AccountType.EXPENSE, debit="12000.00"),
        _line("5103", "Makan", AccountType.EXPENSE, debit="3000.00", credit="1000.00"),
    ]

    summary = build_period_summary(START, END, lines)

    assert len(summary.expense_accounts) == 1
    assert summary.expense_accounts[0].total == Decimal("14000.00")
    assert summary.expense_total == Decimal("14000.00")


def test_revenue_total_is_credit_minus_debit():
    lines = [
        _line("4101", "Gaji", AccountType.REVENUE, credit="5000000.00"),
        _line("4101", "Gaji", AccountType.REVENUE, debit="200000.00", credit="100000.00"),
    ]

    summary = build_period_summary(START, END, lines)

    assert summary.revenue_accounts[0].total == Decimal("4900000.00")
    assert summary.revenue_total == Decimal("4900000.00")


def test_net_result_is_revenue_minus_expense():
    lines = [
        _line("4101", "Gaji", AccountType.REVENUE, credit="5000000.00"),
        _line("5103", "Makan", AccountType.EXPENSE, debit="1200000.00"),
        _line("1101", "Kas", AccountType.ASSET, debit="3800000.00"),
    ]

    summary = build_period_summary(START, END, lines)

    assert summary.revenue_total == Decimal("5000000.00")
    assert summary.expense_total == Decimal("1200000.00")
    assert summary.net_result == Decimal("3800000.00")


def test_totals_include_asset_and_liability_lines():
    lines = [
        _line("5103", "Makan", AccountType.EXPENSE, debit="12000.00"),
        _line("1101", "Kas", AccountType.ASSET, credit="12000.00"),
    ]

    summary = build_period_summary(START, END, lines)

    assert summary.total_debit == Decimal("12000.00")
    assert summary.total_credit == Decimal("12000.00")
    assert summary.expense_total == Decimal("12000.00")
    assert summary.revenue_accounts == ()


def test_accounts_are_listed_by_code_and_only_when_posted():
    lines = [
        _line("5201", "Listrik", AccountType.EXPENSE, debit="100.00"),
        _line("5103", "Makan", AccountType.EXPENSE, debit="200.00"),
        _line("4102", "Bunga", AccountType.REVENUE, credit="50.00"),
        _line("4101", "Gaji", AccountType.REVENUE, credit="300.00"),
    ]

    summary = build_period_summary(START, END, lines)

    assert [a.account_code for a in summary.expense_accounts] == ["5103", "5201"]
    assert [a.account_code for a in summary.revenue_accounts] == ["4101", "4102"]
    assert summary.revenue_accounts[0].account_name == "Gaji"
    assert summary.revenue_accounts[0].account_type is AccountType.REVENUE


def test_account_with_zero_net_is_still_listed():
    lines = [
        _line("5103", "Makan", AccountType.EXPENSE, debit="500.00", credit="500.00"),
    ]

    summary = build_period_summary(START, END, lines)

    assert len(summary.expense_accounts) == 1
    assert summary.expense_accounts[0].total == Decimal("0")


def test_decimal_sums_are_exact():
    lines = [
        _line("5103", "Makan", AccountType.EXPENSE, debit="0.10"),
        _line("5103", "Makan", AccountType.EXPENSE, debit="0.20"),
    ]

    summary = build_period_summary(START, END, lines)

    assert summary.expense_total == Decimal("0.30")


def test_empty_period_returns_zero_totals():
    summary = build_period_summary(START, END, [])

    assert summary.total_debit == Decimal("0")
    assert summary.total_credit == Decimal("0")
    assert summary.revenue_accounts == ()
    assert summary.expense_accounts == ()
    assert summary.net_result == Decimal("0")


def test_single_day_period_is_accepted():
    summary = build_period_summary(START, START, [])

    assert summary.start == START
    assert summary.end == START


@pytest.mark.parametrize(
    ("start", "end"),
    [(date(2026, 2, 1), date(2026, 1, 31)), (date(2027, 1, 1), date(2026, 12, 31))],
)
def test_start_after_end_is_rejected(start, end):
    with pytest.raises(DomainError) as exc:
        validate_period(start, end)
    assert exc.value.code == "invalid_period"

    with pytest.raises(DomainError):
        build_period_summary(start, end, [])
