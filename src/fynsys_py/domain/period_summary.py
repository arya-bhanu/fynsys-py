"""Period summary: Revenue and Expense totals over a date range (Requirement 3.3).

Pure rules with no I/O. The caller passes journal lines already joined to their
account and entry, limited to posting dates inside the period. All amounts are ``Decimal``.

Sign convention: a Revenue total is credit minus debit. An Expense total is debit minus
credit. Both are shown as positive values when they have their normal balance. The
net result is Revenue total minus Expense total.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fynsys_py.domain.accounts import AccountType
from fynsys_py.domain.errors import DomainError

ZERO = Decimal("0")


@dataclass(frozen=True)
class PeriodLine:
    """Debit and credit of one posted journal line, with its account identity."""

    account_code: str
    account_name: str
    account_type: AccountType
    debit: Decimal
    credit: Decimal


@dataclass(frozen=True)
class AccountTotal:
    """Total of one Revenue or Expense account within the period."""

    account_code: str
    account_name: str
    account_type: AccountType
    total: Decimal


@dataclass(frozen=True)
class PeriodSummary:
    """Totals for ``start`` through ``end``, both dates included.

    ``total_debit`` and ``total_credit`` cover every line in the period, including
    Asset and Liability lines. For balanced entries they are equal. Revenue and
    Expense accounts are listed by code, and only accounts with at least one line
    in the period appear.
    """

    start: date
    end: date
    total_debit: Decimal
    total_credit: Decimal
    revenue_accounts: tuple[AccountTotal, ...]
    expense_accounts: tuple[AccountTotal, ...]
    revenue_total: Decimal
    expense_total: Decimal
    net_result: Decimal


@dataclass
class _Bucket:
    """Running debit and credit sums for one account while lines are grouped."""

    account_name: str
    account_type: AccountType
    debit: Decimal = ZERO
    credit: Decimal = ZERO


def validate_period(start: date, end: date) -> None:
    """Reject a period whose start is after its end.

    Raises:
        DomainError: ``invalid_period`` when ``start`` is later than ``end``.
    """
    if start > end:
        raise DomainError(
            "invalid_period",
            "The period start must not be after the period end.",
            {"start": start.isoformat(), "end": end.isoformat()},
        )


def build_period_summary(
    start: date, end: date, lines: Iterable[PeriodLine]
) -> PeriodSummary:
    """Total the period's lines per Revenue and Expense account.

    Revenue total per account is credit minus debit (Requirement 3.3). Expense total per
    account is debit minus credit. Lines on other account types count only toward the
    overall debit and credit totals.

    Raises:
        DomainError: ``invalid_period`` when ``start`` is later than ``end``.
    """
    validate_period(start, end)

    total_debit = ZERO
    total_credit = ZERO
    buckets: dict[str, _Bucket] = {}

    for line in lines:
        total_debit += line.debit
        total_credit += line.credit

        if line.account_type not in (AccountType.REVENUE, AccountType.EXPENSE):
            continue

        bucket = buckets.get(line.account_code)
        if bucket is None:
            bucket = _Bucket(line.account_name, line.account_type)
            buckets[line.account_code] = bucket
        bucket.debit += line.debit
        bucket.credit += line.credit

    revenue_accounts: list[AccountTotal] = []
    expense_accounts: list[AccountTotal] = []

    for code in sorted(buckets):
        bucket = buckets[code]
        if bucket.account_type is AccountType.REVENUE:
            revenue_accounts.append(
                AccountTotal(code, bucket.account_name, bucket.account_type, bucket.credit - bucket.debit)
            )
        else:
            expense_accounts.append(
                AccountTotal(code, bucket.account_name, bucket.account_type, bucket.debit - bucket.credit)
            )

    revenue_total = sum((item.total for item in revenue_accounts), ZERO)
    expense_total = sum((item.total for item in expense_accounts), ZERO)

    return PeriodSummary(
        start=start,
        end=end,
        total_debit=total_debit,
        total_credit=total_credit,
        revenue_accounts=tuple(revenue_accounts),
        expense_accounts=tuple(expense_accounts),
        revenue_total=revenue_total,
        expense_total=expense_total,
        net_result=revenue_total - expense_total,
    )
