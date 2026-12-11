import pytest

from fynsys_py.domain.accounts import AccountType, Classification, validate_new_account
from fynsys_py.domain.errors import DomainError


@pytest.mark.parametrize("account_type", [AccountType.ASSET, AccountType.LIABILITY])
@pytest.mark.parametrize("classification", list(Classification))
def test_asset_and_liability_accept_a_classification(account_type, classification):
    validate_new_account("1101", account_type, classification, allow_override=False)


@pytest.mark.parametrize("account_type", [AccountType.ASSET, AccountType.LIABILITY])
def test_asset_and_liability_require_a_classification(account_type):
    with pytest.raises(DomainError) as exc:
        validate_new_account("1101", account_type, None, allow_override=False)
    assert exc.value.code == "classification_required"
    assert exc.value.details == {"code": "1101", "account_type": account_type.value}


@pytest.mark.parametrize(
    "account_type", [AccountType.EQUITY, AccountType.REVENUE, AccountType.EXPENSE]
)
def test_equity_revenue_expense_accept_no_classification(account_type):
    validate_new_account("3001", account_type, None, allow_override=False)


@pytest.mark.parametrize(
    "account_type", [AccountType.EQUITY, AccountType.REVENUE, AccountType.EXPENSE]
)
@pytest.mark.parametrize("classification", list(Classification))
def test_equity_revenue_expense_reject_a_classification(account_type, classification):
    with pytest.raises(DomainError) as exc:
        validate_new_account("5103", account_type, classification, allow_override=False)
    assert exc.value.code == "classification_not_allowed"


def test_allow_override_does_not_change_the_result():
    validate_new_account("1101", AccountType.ASSET, Classification.CURRENT, allow_override=True)
    with pytest.raises(DomainError):
        validate_new_account("4001", AccountType.REVENUE, Classification.CURRENT, allow_override=True)


def test_string_values_are_accepted_for_account_type():
    validate_new_account("2101", "liability", Classification.NON_CURRENT, allow_override=False)
    with pytest.raises(DomainError):
        validate_new_account("5103", "expense", "current", allow_override=False)
