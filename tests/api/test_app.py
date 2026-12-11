"""App factory, import without a database, and the error envelope (design: Error Handling)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fynsys_py.api.app import create_app
from fynsys_py.api.errors import ERROR_STATUS, status_for_domain_error

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Each row is a code from the design's Error Handling table and its status.
DESIGN_STATUS_TABLE = [
    ("classification_required", 422),
    ("classification_not_allowed", 422),
    ("account_code_exists", 409),
    ("override_not_allowed", 422),
    ("override_reason_required", 422),
    ("unbalanced_entry", 422),
    ("amount_must_be_positive", 422),
    ("investigation_notes_required", 422),
    ("reconciliation_already_closed", 409),
    ("exchange_rate_missing", 422),
    ("exchange_rate_exists", 409),
    ("invalid_purchase_amount", 422),
    ("price_or_rate_missing", 422),
    ("unit_price_exists", 409),
    ("new_account_not_confirmed", 409),
    ("proposed_code_taken", 409),
    ("code_range_exhausted", 422),
    ("receipt_too_large", 422),
    ("receipt_type_not_allowed", 422),
    ("receipt_storage_unavailable", 503),
]


@pytest.mark.parametrize(("code", "status"), DESIGN_STATUS_TABLE)
def test_design_error_codes_map_to_design_status(code: str, status: int) -> None:
    assert status_for_domain_error(code) == status
    assert ERROR_STATUS[code] == status


def test_unknown_domain_error_code_defaults_to_422() -> None:
    assert status_for_domain_error("some_future_rule") == 422


def test_create_app_builds_without_database_or_settings() -> None:
    """Importing and building the app must not read DATABASE_URL.

    A child process runs with DATABASE_URL removed. If the app tried to connect
    or read settings at import, the process would fail.
    """
    env = {key: value for key, value in os.environ.items() if key != "DATABASE_URL"}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from fynsys_py.api.app import create_app; create_app().openapi()",
        ],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr


def test_routes_are_mounted_under_api_v1() -> None:
    paths = create_app().openapi()["paths"]

    assert set(paths) == {
        "/api/v1/accounts",
        "/api/v1/accounts/search",
        "/api/v1/accounts/recent",
        "/api/v1/account-proposals",
        "/api/v1/journal-entries",
        "/api/v1/journal-entries/{entry_id}",
        "/api/v1/reports/income-expense",
        "/api/v1/reports/balance-sheet",
        "/api/v1/reconciliations",
        "/api/v1/reconciliations/{reconciliation_id}",
        "/api/v1/reconciliations/{reconciliation_id}/adjustments",
        "/api/v1/adjustments/{adjustment_id}/cancel",
        "/api/v1/exchange-rates",
        "/api/v1/unit-prices",
        "/api/v1/investment-purchases",
        "/api/v1/investment-valuations",
        "/api/v1/revaluations",
    }


def test_unknown_route_returns_error_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert set(body) == {"error", "message", "details"}
    assert body["error"] == "http_404"


def test_unexpected_exception_returns_generic_500_envelope() -> None:
    app: FastAPI = create_app()

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret connection detail")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/boom")

    assert response.status_code == 500
    body = response.json()
    assert body == {
        "error": "internal_error",
        "message": "An unexpected error occurred.",
        "details": {},
    }
    assert "secret" not in response.text
