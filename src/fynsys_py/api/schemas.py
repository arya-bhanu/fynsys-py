"""Request and response models for the accounts, postings, and reports routers.

Money and unit amounts are strings, never floats (design: API Design). Every account
reference is an ``AccountRef``, so the GL code and name always appear together
(Requirement 12.7).
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from fynsys_py.domain.accounts import AccountType, Classification
from fynsys_py.services.account_search import AccountRef


class AccountCreateIn(BaseModel):
    """Body of ``POST /accounts``. Field rules are checked by ``create_account``."""

    model_config = ConfigDict(extra="forbid")

    gl: str
    account_name: str
    account_type: AccountType
    classification: Classification | None = None
    allow_override: bool = False
    currency: str = "IDR"
    is_cash: bool = False
    is_investment: bool = False


class AccountOut(BaseModel):
    account: AccountRef
    account_type: AccountType
    classification: Classification | None
    currency: str
    allow_override: bool
    is_cash: bool
    is_investment: bool


class AccountSearchOut(BaseModel):
    query: str
    cash_only: bool
    results: list[AccountOut]


class AccountListOut(BaseModel):
    results: list[AccountOut]


class ProposalIn(BaseModel):
    """Body of ``POST /account-proposals``. Nothing is written for this request."""

    model_config = ConfigDict(extra="forbid")

    name: str
    account_type: AccountType


class ProposalOut(BaseModel):
    account: AccountRef
    account_type: AccountType
    classification: Classification | None = None
    requires_classification: bool
    # Set when an existing account matches the name, so the client uses it instead (Requirement 11.5).
    existing_account: AccountRef | None = None


class NewAccountIn(BaseModel):
    """A proposal the user confirms inside a journal entry post (Requirement 11.3)."""

    model_config = ConfigDict(extra="forbid")

    proposed_gl: str
    account_name: str
    account_type: AccountType
    classification: Classification | None = None
    confirmed: bool = False


class EntryIn(BaseModel):
    """The JSON part named ``entry`` of ``POST /journal-entries``.

    ``description`` and ``lines`` are typed as ``Any`` on purpose. The journal form
    parser checks them and reports each field with its line number.
    """

    model_config = ConfigDict(extra="forbid")

    posting_date: str | None = None
    description: Any = None
    lines: Any = None
    new_accounts: list[NewAccountIn] = Field(default_factory=list)


class LineOut(BaseModel):
    side: Literal["debit", "credit"]
    account: AccountRef
    amount: str
    classification: Classification | None
    # Signed like the line: positive for debit, negative for credit (see services/posting.py).
    foreign_amount: str | None
    exchange_rate: str | None


class ReceiptOut(BaseModel):
    file_format: str
    file_bytes: int
    view_url: str | None


class JournalEntryOut(BaseModel):
    id: int
    posting_date: date
    description: str
    lines: list[LineOut]
    receipt: ReceiptOut | None


class PeriodAccountOut(BaseModel):
    account: AccountRef
    account_type: AccountType
    total: str


class IncomeExpenseOut(BaseModel):
    start: date
    end: date
    total_debit: str
    total_credit: str
    revenue_accounts: list[PeriodAccountOut]
    expense_accounts: list[PeriodAccountOut]
    revenue_total: str
    expense_total: str
    net_result: str


# --- Reconciliation, adjustments, currency, revaluation, investments, balance sheet ---


def _reject_float(value: Any) -> Any:
    """Money, rates, and units are sent as strings or integers, never floats."""
    if isinstance(value, float):
        raise ValueError("Send decimal values as strings, not floats.")
    return value


# Decimal inputs. Pydantic parses strings into Decimal without going through float.
DecimalIn = Annotated[Decimal, BeforeValidator(_reject_float)]
MoneyIn = Annotated[
    Decimal, BeforeValidator(_reject_float), Field(max_digits=18, decimal_places=2)
]
Decimal6In = Annotated[
    Decimal, BeforeValidator(_reject_float), Field(max_digits=18, decimal_places=6)
]


class AccountRefIn(BaseModel):
    """An existing account in a request. Only ``gl`` is used. ``account_name`` is ignored."""

    gl: str
    account_name: str | None = None


class ReconciliationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: AccountRefIn
    as_of: date
    external_balance: MoneyIn


class ReconciliationOut(BaseModel):
    id: int
    account: AccountRef
    as_of: date
    external_balance: str
    book_balance: str
    difference: str
    status: Literal["reconciled", "unreconciled"]


class AdjustmentIn(BaseModel):
    """Body of ``POST /reconciliations/{id}/adjustments``. Blank notes are checked by the service."""

    model_config = ConfigDict(extra="forbid")

    offset_account: AccountRefIn
    investigation_notes: str


class AdjustmentOut(BaseModel):
    id: int
    reconciliation_id: int
    journal_entry_id: int
    posting_date: date
    amount: str
    offset_account: AccountRef
    investigation_notes: str
    status: Literal["posted", "cancelled"]
    reversal_entry_id: int | None


class AdjustmentResultOut(BaseModel):
    """An adjustment with its reconciliation, recalculated after the change."""

    adjustment: AdjustmentOut
    reconciliation: ReconciliationOut


class AdjustmentListOut(BaseModel):
    results: list[AdjustmentOut]


class ExchangeRateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: str = Field(min_length=3, max_length=3)
    idr_per_unit: Decimal6In
    rate_date: date | None = None


class ExchangeRateOut(BaseModel):
    currency: str
    idr_per_unit: str
    rate_date: date


class UnitPriceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: AccountRefIn
    unit_price: Decimal6In
    price_date: date | None = None


class UnitPriceOut(BaseModel):
    account: AccountRef
    unit_price: str
    price_date: date


class InvestmentPurchaseIn(BaseModel):
    """Amount rules (positive cost, fee of zero or more) are checked by the service."""

    model_config = ConfigDict(extra="forbid")

    posting_date: date | None = None
    investment_account: AccountRefIn
    cash_account: AccountRefIn
    fee_expense_account: AccountRefIn
    acquisition_cost: DecimalIn
    transaction_fee: DecimalIn = Decimal("0")


class InvestmentPurchaseOut(BaseModel):
    lot_id: int
    units: str
    acquisition_cost: str
    transaction_fee: str
    purchase_unit_price: str
    purchase_rate: str
    journal_entry_id: int


class RevaluationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date
    mode: Literal["preview", "post"] = "preview"
    exchange_difference_account: AccountRefIn | None = None

    @model_validator(mode="after")
    def _account_needed_to_post(self) -> "RevaluationIn":
        if self.mode == "post" and self.exchange_difference_account is None:
            raise ValueError("exchange_difference_account is required when mode is post.")
        return self


class RevaluationLineOut(BaseModel):
    account: AccountRef
    currency: str
    foreign_balance: str
    target_idr: str
    book_idr: str
    difference_idr: str


class RevaluationOut(BaseModel):
    as_of: date
    mode: Literal["preview", "post"]
    lines: list[RevaluationLineOut]
    # Empty for a preview. For a post, one id per account with a non-zero difference.
    journal_entry_ids: list[int]


class InvestmentValuationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    investment_account: AccountRefIn
    as_of: date
    mode: Literal["preview", "post"] = "preview"
    gain_loss_account: AccountRefIn | None = None

    @model_validator(mode="after")
    def _account_needed_to_post(self) -> "InvestmentValuationIn":
        if self.mode == "post" and self.gain_loss_account is None:
            raise ValueError("gain_loss_account is required when mode is post.")
        return self


class LotValuationOut(BaseModel):
    lot_id: int
    market_value: str
    acquisition_cost: str
    unrealized_gain: str
    price_effect: str
    currency_effect: str


class InvestmentValuationOut(BaseModel):
    investment_account: AccountRef
    as_of: date
    mode: Literal["preview", "post"]
    lots: list[LotValuationOut]
    total_market_value: str
    # Set only for a post. ``None`` when the difference is zero (Requirement 9.10).
    journal_entry_id: int | None


class BucketOut(BaseModel):
    current: str
    non_current: str
    total: str


class EquityOut(BaseModel):
    capital: str
    period_result: str
    total: str


class BalanceSheetOut(BaseModel):
    as_of: date
    assets: BucketOut
    liabilities: BucketOut
    equity: EquityOut
    is_balanced: bool
    imbalance: str
