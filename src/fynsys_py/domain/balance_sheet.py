"""Balance sheet grouping and imbalance check (Requirements 6.1 to 6.6).

Pure rules with no I/O. The caller passes journal line totals that are already
limited to posting dates on or before ``as_of``. All amounts are ``Decimal``.

Sign convention for the report: every bucket is shown as a positive value when
it has its normal balance. Assets use debit minus credit. Liabilities, Equity,
Revenue, and Expense use credit minus debit.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fynsys_py.domain.accounts import AccountType, Classification
from fynsys_py.domain.errors import DomainError

ZERO = Decimal("0")


@dataclass(frozen=True)
class LineBalance:
    """Debit and credit of one posted journal line.

    ``classification`` is the snapshot stored on the line, so a Classification_Override
    is already applied. It is required for Asset and Liability lines and ignored for others.
    """

    account_type: AccountType
    classification: Classification | None
    debit: Decimal
    credit: Decimal


@dataclass(frozen=True)
class BalanceSheet:
    """Balance sheet at ``as_of``.

    ``period_result`` is Revenue minus Expense up to ``as_of``. It is part of
    ``total_equity``. ``imbalance`` is ``total_assets - (total_liabilities + total_equity)``.
    ``is_balanced`` is true only when ``imbalance`` is zero.
    """

    as_of: date
    current_assets: Decimal
    non_current_assets: Decimal
    current_liabilities: Decimal
    non_current_liabilities: Decimal
    equity_capital: Decimal
    period_result: Decimal
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal
    is_balanced: bool
    imbalance: Decimal


def build_balance_sheet(as_of: date, lines: Iterable[LineBalance]) -> BalanceSheet:
    """Group line balances into the balance sheet buckets.

    Asset lines are grouped by their classification into current and non-current
    assets (Requirement 6.1). Liability lines are grouped the same way (Requirement 6.2).
    Equity accounts form ``equity_capital``. ``period_result`` is Revenue credits minus
    Revenue debits, minus Expense debits minus Expense credits (Requirement 6.3).

    Raises:
        DomainError: ``classification_required`` when an Asset or Liability line has no classification.
    """
    current_assets = ZERO
    non_current_assets = ZERO
    current_liabilities = ZERO
    non_current_liabilities = ZERO
    equity_capital = ZERO
    period_result = ZERO

    for line in lines:
        debit_minus_credit = line.debit - line.credit

        if line.account_type is AccountType.ASSET:
            if line.classification is Classification.CURRENT:
                current_assets += debit_minus_credit
            elif line.classification is Classification.NON_CURRENT:
                non_current_assets += debit_minus_credit
            else:
                raise _missing_classification(line)

        elif line.account_type is AccountType.LIABILITY:
            if line.classification is Classification.CURRENT:
                current_liabilities -= debit_minus_credit
            elif line.classification is Classification.NON_CURRENT:
                non_current_liabilities -= debit_minus_credit
            else:
                raise _missing_classification(line)

        elif line.account_type is AccountType.EQUITY:
            equity_capital -= debit_minus_credit

        elif line.account_type is AccountType.REVENUE:
            # Revenue contributes credit minus debit to the period result.
            period_result -= debit_minus_credit

        elif line.account_type is AccountType.EXPENSE:
            # Expense reduces the period result by debit minus credit.
            period_result -= debit_minus_credit

    total_assets = current_assets + non_current_assets
    total_liabilities = current_liabilities + non_current_liabilities
    total_equity = equity_capital + period_result
    imbalance = total_assets - (total_liabilities + total_equity)

    return BalanceSheet(
        as_of=as_of,
        current_assets=current_assets,
        non_current_assets=non_current_assets,
        current_liabilities=current_liabilities,
        non_current_liabilities=non_current_liabilities,
        equity_capital=equity_capital,
        period_result=period_result,
        total_assets=total_assets,
        total_liabilities=total_liabilities,
        total_equity=total_equity,
        is_balanced=imbalance == ZERO,
        imbalance=imbalance,
    )


def _missing_classification(line: LineBalance) -> DomainError:
    return DomainError(
        "classification_required",
        f"A {line.account_type.value} line has no classification, so it cannot be placed "
        "on the balance sheet.",
        {"account_type": line.account_type.value},
    )
