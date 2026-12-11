from decimal import Decimal

import pytest

from fynsys_py.domain.accounts import AccountType, Classification
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import (
    Account,
    LineInput,
    UnbalancedEntryError,
    check_entry_balanced,
    resolve_line_classification,
)


def _line(code: str, **kwargs) -> LineInput:
    return LineInput(account_code=code, side=kwargs.pop("side", "debit"), amount=Decimal("1"), **kwargs)


def test_line_inherits_asset_classification_without_override():
    account = Account("1101", AccountType.ASSET, Classification.CURRENT)
    assert resolve_line_classification(account, _line("1101")) is Classification.CURRENT


def test_line_inherits_liability_classification_without_override():
    account = Account("2101", AccountType.LIABILITY, Classification.NON_CURRENT, allow_override=True)
    assert resolve_line_classification(account, _line("2101")) is Classification.NON_CURRENT


@pytest.mark.parametrize(
    "account_type", [AccountType.EQUITY, AccountType.REVENUE, AccountType.EXPENSE]
)
def test_unclassified_account_resolves_to_none(account_type):
    account = Account("5103", account_type, None)
    assert resolve_line_classification(account, _line("5103")) is None


def test_override_is_used_when_allowed_and_reason_present():
    account = Account("1101", AccountType.ASSET, Classification.CURRENT, allow_override=True)
    line = _line(
        "1101",
        classification_override=Classification.NON_CURRENT,
        override_reason="Deposito 12 bulan",
    )
    assert resolve_line_classification(account, line) is Classification.NON_CURRENT


@pytest.mark.parametrize("reason", [None, "", "   ", "\t\n"])
def test_override_with_blank_reason_is_rejected(reason):
    account = Account("1101", AccountType.ASSET, Classification.CURRENT, allow_override=True)
    line = _line(
        "1101",
        classification_override=Classification.NON_CURRENT,
        override_reason=reason,
    )
    with pytest.raises(DomainError) as exc:
        resolve_line_classification(account, line)
    assert exc.value.code == "override_reason_required"


def test_override_on_account_without_permission_is_rejected_even_with_reason():
    account = Account("1101", AccountType.ASSET, Classification.CURRENT, allow_override=False)
    line = _line(
        "1101",
        classification_override=Classification.NON_CURRENT,
        override_reason="Alasan",
    )
    with pytest.raises(DomainError) as exc:
        resolve_line_classification(account, line)
    assert exc.value.code == "override_not_allowed"


def test_override_on_unclassified_account_type_is_rejected():
    account = Account("5103", AccountType.EXPENSE, None, allow_override=True)
    line = _line(
        "5103",
        classification_override=Classification.CURRENT,
        override_reason="Alasan",
    )
    with pytest.raises(DomainError) as exc:
        resolve_line_classification(account, line)
    assert exc.value.code == "classification_not_allowed"


def test_resolve_rejects_line_for_a_different_account():
    account = Account("1101", AccountType.ASSET, Classification.CURRENT)
    with pytest.raises(ValueError):
        resolve_line_classification(account, _line("1102"))


def test_balanced_entry_passes():
    lines = [
        LineInput("5103", "debit", Decimal("12000.00")),
        LineInput("1101", "credit", Decimal("12000.00")),
    ]
    check_entry_balanced(lines)


def test_decimal_amounts_balance_exactly():
    lines = [
        LineInput("1101", "debit", Decimal("0.10")),
        LineInput("1102", "debit", Decimal("0.20")),
        LineInput("4001", "credit", Decimal("0.30")),
    ]
    check_entry_balanced(lines)


def test_empty_line_list_is_balanced():
    check_entry_balanced([])


def test_unbalanced_entry_reports_debit_minus_credit():
    lines = [
        LineInput("5103", "debit", Decimal("12000.00")),
        LineInput("1101", "credit", Decimal("10000.50")),
    ]
    with pytest.raises(UnbalancedEntryError) as exc:
        check_entry_balanced(lines)
    assert exc.value.difference == Decimal("1999.50")
    assert exc.value.code == "unbalanced_entry"
    assert exc.value.details == {"difference": "1999.50"}


def test_unbalanced_entry_with_credit_excess_gives_negative_difference():
    lines = [
        LineInput("5103", "debit", Decimal("5")),
        LineInput("1101", "credit", Decimal("7")),
    ]
    with pytest.raises(UnbalancedEntryError) as exc:
        check_entry_balanced(lines)
    assert exc.value.difference == Decimal("-2")


def test_unknown_side_is_rejected():
    lines = [LineInput("5103", "both", Decimal("5"))]  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        check_entry_balanced(lines)
