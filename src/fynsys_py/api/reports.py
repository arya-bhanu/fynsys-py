"""Period summary endpoint: income and expense totals for a date range (Requirement 3.3)."""

from datetime import date

from fastapi import APIRouter, Query

from fynsys_py.api.deps import SessionDep
from fynsys_py.api.schemas import IncomeExpenseOut
from fynsys_py.api.serializers import income_expense_out
from fynsys_py.services.period_summary import summarize_period

router = APIRouter(tags=["reports"])


@router.get("/reports/income-expense", response_model=IncomeExpenseOut)
def income_expense_endpoint(
    session: SessionDep,
    start: date = Query(alias="from"),
    end: date = Query(alias="to"),
) -> IncomeExpenseOut:
    """Totals per Revenue and Expense account, with both dates included. Sends 422 with ``invalid_period`` when ``from`` is after ``to``."""
    summary = summarize_period(session, start, end)
    return income_expense_out(summary)
