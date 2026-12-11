"""Error envelope and HTTP status mapping (design: Error Handling).

Every error response has one shape::

    {"error": "<code>", "message": "<text>", "details": {...}}

``DomainError.code`` decides the HTTP status through ``ERROR_STATUS``. Codes that
are not listed fall back to 422, because every domain error is a rule the request
broke. Framework errors (request validation, unknown routes) use the same shape.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from fynsys_py.domain.errors import DomainError

DEFAULT_DOMAIN_ERROR_STATUS = 422

# Codes from the design's Error Handling table, plus the codes used by the
# routers in this package. Each row names the requirement it comes from.
UNPROCESSABLE_CODES: frozenset[str] = frozenset(
    {
        # Chart of accounts (Requirement 1)
        "account_code_required",
        "account_name_required",
        "invalid_account_type",
        "invalid_classification",
        "classification_required",
        "classification_not_allowed",
        "invalid_currency",
        "flag_requires_asset",
        # Journal posting (Requirements 2, 3)
        "invalid_journal_form",
        "unbalanced_entry",
        "amount_must_be_positive",
        "amount_precision_exceeded",
        "entry_requires_two_lines",
        "account_not_found",
        "override_not_allowed",
        "override_reason_required",
        "foreign_amount_missing",
        "journal_entry_rejected",
        "receipt_with_new_accounts_unsupported",
        # Period summary and search (Requirements 3.3, 12.1)
        "invalid_period",
        "invalid_search_limit",
        # Reconciliation and adjustments (Requirements 4, 5)
        "investigation_notes_required",
        "reconciliation_requires_asset",
        "offset_account_same_as_reconciled",
        # Currency, revaluation, and investments (Requirements 7, 8, 9)
        "exchange_rate_missing",
        "exchange_account_type_invalid",
        "exchange_account_must_be_base_currency",
        "invalid_purchase_amount",
        "price_or_rate_missing",
        "unit_price_must_be_positive",
        "not_investment_account",
        "investment_requires_foreign_currency",
        "cash_account_not_asset",
        "fee_account_not_expense",
        "purchase_accounts_must_differ",
        "gain_loss_account_type_invalid",
        "gain_loss_account_must_be_base_currency",
        # Inline accounts (Requirement 11)
        "code_range_exhausted",
        # Receipts (Requirement 10)
        "receipt_too_large",
        "receipt_type_not_allowed",
    }
)

ERROR_STATUS: dict[str, int] = {
    # Conflicts with existing data (Requirements 1.4, 5.1, 7.4, 9.5, 11.4, 11.7)
    "account_code_exists": 409,
    "account_rejected": 409,
    "reconciliation_already_closed": 409,
    "exchange_rate_exists": 409,
    "unit_price_exists": 409,
    "new_account_not_confirmed": 409,
    "proposed_code_taken": 409,
    "adjustment_already_cancelled": 409,
    # Not found
    "journal_entry_not_found": 404,
    "reconciliation_not_found": 404,
    "adjustment_not_found": 404,
    # External storage unreachable (Requirement 10.6)
    "receipt_storage_unavailable": 503,
}

for _code in UNPROCESSABLE_CODES:
    ERROR_STATUS.setdefault(_code, DEFAULT_DOMAIN_ERROR_STATUS)


def status_for_domain_error(code: str) -> int:
    """Return the HTTP status for a domain error code."""
    return ERROR_STATUS.get(code, DEFAULT_DOMAIN_ERROR_STATUS)


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    """Build the error envelope. ``details`` is always an object."""
    return {
        "error": code,
        "message": message,
        "details": jsonable_encoder(details) if details else {},
    }


async def _domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(
        status_code=status_for_domain_error(exc.code),
        content=error_body(exc.code, exc.message, exc.details),
    )


async def _validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Only location, message, and type are returned. The raw input is left out.
    errors = [
        {"loc": list(err["loc"]), "msg": err["msg"], "type": err["type"]}
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=error_body(
            "validation_error",
            "The request is not valid.",
            {"errors": errors},
        ),
    )


async def _http_error_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    message = exc.detail if isinstance(exc.detail, str) else "Request failed."
    return JSONResponse(
        status_code=exc.status_code,
        content=error_body(f"http_{exc.status_code}", message),
        headers=getattr(exc, "headers", None),
    )


async def _unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # The exception text can include SQL or driver details, so it is not returned.
    return JSONResponse(
        status_code=500,
        content=error_body("internal_error", "An unexpected error occurred."),
    )


def register_error_handlers(app: FastAPI) -> None:
    """Attach the envelope handlers to ``app``."""
    app.add_exception_handler(DomainError, _domain_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)
    app.add_exception_handler(Exception, _unexpected_error_handler)
