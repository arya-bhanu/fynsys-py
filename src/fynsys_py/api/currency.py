"""Exchange rate endpoints (Requirement 7)."""

from datetime import date

from fastapi import APIRouter, Query

from fynsys_py.api.deps import SessionDep
from fynsys_py.api.schemas import ExchangeRateIn, ExchangeRateOut
from fynsys_py.api.serializers import format_units
from fynsys_py.services.currency import get_exchange_rate, save_exchange_rate

router = APIRouter(tags=["currency"])


@router.post("/exchange-rates", status_code=201, response_model=ExchangeRateOut)
def save_exchange_rate_endpoint(body: ExchangeRateIn, session: SessionDep) -> ExchangeRateOut:
    """Save the IDR value of one unit of a currency. ``rate_date`` defaults to today.

    Sends 409 with ``exchange_rate_exists`` for a duplicate currency and date, and keeps the existing rate.
    """
    rate = save_exchange_rate(
        session, body.currency.upper(), body.idr_per_unit, body.rate_date
    )
    session.commit()
    return ExchangeRateOut(
        currency=rate.currency,
        idr_per_unit=format_units(rate.idr_per_unit),
        rate_date=rate.rate_date,
    )


@router.get("/exchange-rates", response_model=ExchangeRateOut)
def get_exchange_rate_endpoint(
    session: SessionDep,
    currency: str = Query(min_length=3, max_length=3),
    rate_date: date | None = Query(default=None),
) -> ExchangeRateOut:
    """Read the stored rate. Sends 422 with ``exchange_rate_missing`` when none exists for the date."""
    on = rate_date or date.today()
    code = currency.upper()
    return ExchangeRateOut(
        currency=code,
        idr_per_unit=format_units(get_exchange_rate(session, code, on)),
        rate_date=on,
    )
