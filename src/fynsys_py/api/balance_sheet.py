"""Balance sheet endpoint (Requirement 6)."""

from datetime import date

from fastapi import APIRouter, Query

from fynsys_py.api.deps import SessionDep
from fynsys_py.api.schemas import BalanceSheetOut
from fynsys_py.api.serializers import balance_sheet_out
from fynsys_py.services.balance_sheet import get_balance_sheet

router = APIRouter(tags=["reports"])


@router.get("/reports/balance-sheet", response_model=BalanceSheetOut)
def balance_sheet_endpoint(
    session: SessionDep, as_of: date | None = Query(default=None)
) -> BalanceSheetOut:
    """Balance sheet at ``as_of`` (default today). Sends 200 with ``is_balanced: false`` and ``imbalance`` when the books do not balance."""
    return balance_sheet_out(get_balance_sheet(session, as_of or date.today()))
