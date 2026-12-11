"""FastAPI application factory.

``create_app()`` builds the app without connecting to a database. The engine is
created on the first request (see ``deps.py``), so importing this module is safe
without a database or ``DATABASE_URL``.

Run with: ``uvicorn fynsys_py.api.app:app``
"""

from fastapi import FastAPI

from fynsys_py.api.accounts import router as accounts_router
from fynsys_py.api.balance_sheet import router as balance_sheet_router
from fynsys_py.api.currency import router as currency_router
from fynsys_py.api.errors import register_error_handlers
from fynsys_py.api.investments import router as investments_router
from fynsys_py.api.postings import router as postings_router
from fynsys_py.api.reconciliations import router as reconciliations_router
from fynsys_py.api.reports import router as reports_router
from fynsys_py.api.revaluations import router as revaluations_router

API_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    """Build the FastAPI app with all routers and the error envelope."""
    app = FastAPI(title="Simple Accounting System", version="0.1.0")
    register_error_handlers(app)
    app.include_router(accounts_router, prefix=API_PREFIX)
    app.include_router(postings_router, prefix=API_PREFIX)
    app.include_router(reports_router, prefix=API_PREFIX)
    app.include_router(balance_sheet_router, prefix=API_PREFIX)
    app.include_router(reconciliations_router, prefix=API_PREFIX)
    app.include_router(currency_router, prefix=API_PREFIX)
    app.include_router(revaluations_router, prefix=API_PREFIX)
    app.include_router(investments_router, prefix=API_PREFIX)
    return app


app = create_app()
