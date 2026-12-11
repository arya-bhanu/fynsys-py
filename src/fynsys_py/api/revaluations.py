"""Foreign currency revaluation endpoint (Requirement 8)."""

from fastapi import APIRouter

from fynsys_py.api.deps import SessionDep
from fynsys_py.api.lookups import account_by_code
from fynsys_py.api.schemas import RevaluationIn, RevaluationOut
from fynsys_py.api.serializers import revaluation_line_out
from fynsys_py.services.revaluation import post_revaluation, revaluation_plan

router = APIRouter(tags=["revaluations"])


@router.post("/revaluations", response_model=RevaluationOut)
def revaluation_endpoint(body: RevaluationIn, session: SessionDep) -> RevaluationOut:
    """Preview or post a revaluation.

    ``preview`` writes nothing. ``post`` writes one entry per account with a non-zero
    difference. A missing rate on the date rejects the whole run with 422
    ``exchange_rate_missing``, and nothing is written (Requirement 8.5).
    """
    if body.mode == "preview":
        plan = revaluation_plan(session, body.as_of)
        entry_ids: list[int] = []
    else:
        assert body.exchange_difference_account is not None  # checked by the schema
        # The plan is read before posting, so the response shows the differences that were posted.
        plan = revaluation_plan(session, body.as_of)
        entries = post_revaluation(session, body.as_of, body.exchange_difference_account.gl)
        entry_ids = [entry.id for entry in entries]

    lines = [
        revaluation_line_out(line, account_by_code(session, line.account_code).name)
        for line in plan
    ]
    return RevaluationOut(
        as_of=body.as_of, mode=body.mode, lines=lines, journal_entry_ids=entry_ids
    )
