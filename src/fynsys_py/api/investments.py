"""Investment endpoints: unit prices, purchases, and valuation (Requirement 9)."""

from datetime import date
from decimal import Decimal

from fastapi import APIRouter

from fynsys_py.api.deps import SessionDep
from fynsys_py.api.lookups import account_by_code
from fynsys_py.api.schemas import (
    InvestmentPurchaseIn,
    InvestmentPurchaseOut,
    InvestmentValuationIn,
    InvestmentValuationOut,
    UnitPriceIn,
    UnitPriceOut,
)
from fynsys_py.api.serializers import format_idr, format_units, lot_valuation_out
from fynsys_py.domain.investments import InvestmentPurchase
from fynsys_py.services.account_search import to_account_ref
from fynsys_py.services.investment_valuation_posting import post_investment_valuation
from fynsys_py.services.investments import record_investment_purchase
from fynsys_py.services.unit_price import save_unit_price
from fynsys_py.services.valuation import valuate_investment

router = APIRouter(tags=["investments"])


@router.post("/unit-prices", status_code=201, response_model=UnitPriceOut)
def save_unit_price_endpoint(body: UnitPriceIn, session: SessionDep) -> UnitPriceOut:
    """Save a unit price. ``price_date`` defaults to today.

    Sends 409 with ``unit_price_exists`` for a duplicate account and date, and keeps the existing price.
    """
    row = save_unit_price(session, body.account.gl, body.unit_price, body.price_date)
    return UnitPriceOut(
        account=to_account_ref(account_by_code(session, body.account.gl)),
        unit_price=format_units(row.unit_price),
        price_date=row.price_date,
    )


@router.post("/investment-purchases", status_code=201, response_model=InvestmentPurchaseOut)
def record_purchase_endpoint(
    body: InvestmentPurchaseIn, session: SessionDep
) -> InvestmentPurchaseOut:
    """Record an index purchase (Requirements 9.1 to 9.3, 9.7).

    Sends 422 with ``invalid_purchase_amount`` for a cost of zero or less or a negative fee,
    and ``price_or_rate_missing`` when the unit price or rate is missing on the date.
    """
    lot = record_investment_purchase(
        session,
        InvestmentPurchase(
            investment_account_code=body.investment_account.gl,
            cash_account_code=body.cash_account.gl,
            fee_expense_account_code=body.fee_expense_account.gl,
            purchase_date=body.posting_date or date.today(),
            acquisition_cost_idr=body.acquisition_cost,
            transaction_fee_idr=body.transaction_fee,
        ),
    )
    return InvestmentPurchaseOut(
        lot_id=lot.id,
        units=format_units(lot.units),
        acquisition_cost=format_idr(lot.acquisition_cost),
        transaction_fee=format_idr(lot.transaction_fee),
        purchase_unit_price=format_units(lot.purchase_unit_price),
        purchase_rate=format_units(lot.purchase_rate),
        journal_entry_id=lot.journal_entry_id,
    )


@router.post("/investment-valuations", response_model=InvestmentValuationOut)
def investment_valuation_endpoint(
    body: InvestmentValuationIn, session: SessionDep
) -> InvestmentValuationOut:
    """Preview or post a valuation (Requirements 9.6, 9.8 to 9.10).

    ``preview`` writes nothing. ``post`` returns ``journal_entry_id``, or ``null`` when the
    book value already equals the market value.
    """
    code = body.investment_account.gl
    lots = valuate_investment(session, code, body.as_of)
    entry_id: int | None = None
    if body.mode == "post":
        assert body.gain_loss_account is not None  # checked by the schema
        entry = post_investment_valuation(session, code, body.as_of, body.gain_loss_account.gl)
        entry_id = entry.id if entry is not None else None

    total = sum((item.market_value_idr for item in lots), Decimal("0"))
    return InvestmentValuationOut(
        investment_account=to_account_ref(account_by_code(session, code)),
        as_of=body.as_of,
        mode=body.mode,
        lots=[lot_valuation_out(item) for item in lots],
        total_market_value=format_idr(total),
        journal_entry_id=entry_id,
    )
