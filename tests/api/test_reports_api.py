"""Period summary endpoint (Requirement 3.3)."""

from api_support import ApiHelper, simple_entry


def _seed(api: ApiHelper) -> None:
    api.create_account("1101", "Kas Brimo 1", "asset", "current", is_cash=True)
    api.create_account("4101", "Gaji", "revenue")
    api.create_account("5103", "Makan", "expense")
    api.post_entry(simple_entry("5103", "1101", "300.00", posting_date="2026-01-10"))
    api.post_entry(simple_entry("1101", "4101", "1000.00", posting_date="2026-01-15"))
    api.post_entry(simple_entry("5103", "1101", "50.00", posting_date="2026-02-01"))


def test_income_expense_totals_only_include_the_period(api: ApiHelper) -> None:
    _seed(api)

    response = api.client.get(
        "/api/v1/reports/income-expense", params={"from": "2026-01-01", "to": "2026-01-31"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["start"] == "2026-01-01"
    assert body["end"] == "2026-01-31"
    assert body["total_debit"] == "1300.00"
    assert body["total_credit"] == "1300.00"
    assert body["revenue_total"] == "1000.00"
    assert body["expense_total"] == "300.00"
    assert body["net_result"] == "700.00"
    assert body["revenue_accounts"] == [
        {
            "account": {"gl": "4101", "account_name": "Gaji"},
            "account_type": "revenue",
            "total": "1000.00",
        }
    ]
    assert body["expense_accounts"] == [
        {
            "account": {"gl": "5103", "account_name": "Makan"},
            "account_type": "expense",
            "total": "300.00",
        }
    ]


def test_period_start_after_end_returns_422(api: ApiHelper) -> None:
    response = api.client.get(
        "/api/v1/reports/income-expense", params={"from": "2026-02-01", "to": "2026-01-01"}
    )

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_period"


def test_missing_period_bound_returns_validation_error(api: ApiHelper) -> None:
    response = api.client.get("/api/v1/reports/income-expense", params={"from": "2026-01-01"})

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"
