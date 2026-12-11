"""Reconciliation and adjustment endpoints (Requirements 4 and 5)."""

from fastapi import APIRouter

from fynsys_py.api.deps import SessionDep
from fynsys_py.api.lookups import account_by_code
from fynsys_py.api.schemas import (
    AdjustmentIn,
    AdjustmentListOut,
    AdjustmentResultOut,
    ReconciliationIn,
    ReconciliationOut,
)
from fynsys_py.api.serializers import (
    adjustment_out,
    live_reconciliation_out,
    reconciliation_out,
)
from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Adjustment, Reconciliation
from fynsys_py.services.adjustments import (
    AdjustmentInput,
    AdjustmentView,
    cancel_adjustment,
    create_adjustment,
    list_adjustments,
)
from fynsys_py.services.reconciliation import recalculate_reconciliation

router = APIRouter(tags=["reconciliations"])


@router.post("/reconciliations", status_code=201, response_model=ReconciliationOut)
def create_reconciliation_endpoint(
    body: ReconciliationIn, session: SessionDep
) -> ReconciliationOut:
    """Start a reconciliation of an Asset account against an external balance (Requirements 4.1 to 4.4).

    The response has the book balance, the difference (external minus book), and the status.
    Sends 422 with ``reconciliation_requires_asset`` for a non-Asset account.
    """
    account = account_by_code(session, body.account.gl)
    reconciliation = Reconciliation(
        account_id=account.id,
        as_of_date=body.as_of,
        external_balance=body.external_balance,
        # Replaced by the recalculation below, before anything is committed.
        book_balance=0,
        difference=0,
    )
    session.add(reconciliation)
    session.flush()
    recalculate_reconciliation(session, reconciliation)
    session.commit()
    return reconciliation_out(session, reconciliation)


@router.get("/reconciliations/{reconciliation_id}", response_model=ReconciliationOut)
def get_reconciliation_endpoint(
    reconciliation_id: int, session: SessionDep
) -> ReconciliationOut:
    """Read a reconciliation with the book balance, difference, and status from the current journal."""
    return live_reconciliation_out(session, _load_reconciliation(session, reconciliation_id))


@router.post(
    "/reconciliations/{reconciliation_id}/adjustments",
    status_code=201,
    response_model=AdjustmentResultOut,
)
def create_adjustment_endpoint(
    reconciliation_id: int, body: AdjustmentIn, session: SessionDep
) -> AdjustmentResultOut:
    """Post an adjustment that closes the difference (Requirements 5.1 to 5.5).

    Sends 422 with ``investigation_notes_required`` for blank notes, and 409 with
    ``reconciliation_already_closed`` when the difference is already zero.
    """
    adjustment = create_adjustment(
        session,
        AdjustmentInput(
            reconciliation_id=reconciliation_id,
            offset_account_code=body.offset_account.gl,
            investigation_notes=body.investigation_notes,
        ),
    )
    return _result(session, adjustment.id, reconciliation_id)


@router.get(
    "/reconciliations/{reconciliation_id}/adjustments", response_model=AdjustmentListOut
)
def list_adjustments_endpoint(
    reconciliation_id: int, session: SessionDep
) -> AdjustmentListOut:
    """List adjustments with date, amount, offset account, and notes (Requirement 5.8)."""
    views = list_adjustments(session, reconciliation_id)
    return AdjustmentListOut(
        results=[adjustment_out(view, reconciliation_id) for view in views]
    )


@router.post("/adjustments/{adjustment_id}/cancel", response_model=AdjustmentResultOut)
def cancel_adjustment_endpoint(
    adjustment_id: int, session: SessionDep
) -> AdjustmentResultOut:
    """Cancel an adjustment by posting a Reversal. The original row is kept (Requirement 5.7)."""
    adjustment = session.get(Adjustment, adjustment_id)
    if adjustment is None:
        raise DomainError(
            "adjustment_not_found",
            f"Adjustment {adjustment_id} does not exist.",
            {"adjustment_id": adjustment_id},
        )
    reconciliation_id = adjustment.reconciliation_id
    cancel_adjustment(session, adjustment_id)
    return _result(session, adjustment_id, reconciliation_id)


def _load_reconciliation(session: SessionDep, reconciliation_id: int) -> Reconciliation:
    reconciliation = session.get(Reconciliation, reconciliation_id)
    if reconciliation is None:
        raise DomainError(
            "reconciliation_not_found",
            f"Reconciliation {reconciliation_id} does not exist.",
            {"reconciliation_id": reconciliation_id},
        )
    return reconciliation


def _result(
    session: SessionDep, adjustment_id: int, reconciliation_id: int
) -> AdjustmentResultOut:
    view: AdjustmentView = next(
        item
        for item in list_adjustments(session, reconciliation_id)
        if item.adjustment_id == adjustment_id
    )
    reconciliation = _load_reconciliation(session, reconciliation_id)
    return AdjustmentResultOut(
        adjustment=adjustment_out(view, reconciliation_id),
        reconciliation=reconciliation_out(session, reconciliation),
    )
