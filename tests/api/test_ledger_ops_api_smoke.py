"""Smoke tests for the reconciliation, adjustment, currency, revaluation, investment, and balance sheet routers.

The full API suite (task 11.3) covers the error paths in depth.
"""

from api_support import ApiHelper, simple_entry

V1 = "/api/v1"


def test_exchange_rate_save_duplicate_and_read(api: ApiHelper) -> None:
    body = {"currency": "usd", "idr_per_unit": "15000.00", "rate_date": "2026-01-10"}

    created = api.client.post(f"{V1}/exchange-rates", json=body)
    duplicate = api.client.post(f"{V1}/exchange-rates", json=body)
    read = api.client.get(
        f"{V1}/exchange-rates", params={"currency": "USD", "rate_date": "2026-01-10"}
    )
    missing = api.client.get(
        f"{V1}/exchange-rates", params={"currency": "USD", "rate_date": "2026-01-11"}
    )

    assert created.status_code == 201
    assert created.json()["idr_per_unit"] == "15000.000000"
    assert duplicate.status_code == 409
    assert duplicate.json()["error"] == "exchange_rate_exists"
    assert read.json()["idr_per_unit"] == "15000.000000"
    assert missing.status_code == 422
    assert missing.json()["error"] == "exchange_rate_missing"


def test_float_money_is_rejected(api: ApiHelper) -> None:
    response = api.client.post(
        f"{V1}/exchange-rates", json={"currency": "USD", "idr_per_unit": 15000.5}
    )

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_reconcile_adjust_cancel_and_balance_sheet(api: ApiHelper) -> None:
    api.create_account("1101", "Kas", "asset", "current", is_cash=True)
    api.create_account("3101", "Modal", "equity")
    api.create_account("5103", "Selisih", "expense")
    assert api.post_entry(simple_entry("1101", "3101", "1000.00")).status_code == 201

    created = api.client.post(
        f"{V1}/reconciliations",
        json={"account": {"gl": "1101"}, "as_of": "2026-01-31", "external_balance": "900.00"},
    )
    assert created.status_code == 201
    rec = created.json()
    assert (rec["book_balance"], rec["difference"], rec["status"]) == (
        "1000.00",
        "-100.00",
        "unreconciled",
    )

    blank = api.client.post(
        f"{V1}/reconciliations/{rec['id']}/adjustments",
        json={"offset_account": {"gl": "5103"}, "investigation_notes": "  "},
    )
    assert blank.status_code == 422
    assert blank.json()["error"] == "investigation_notes_required"

    adjusted = api.client.post(
        f"{V1}/reconciliations/{rec['id']}/adjustments",
        json={"offset_account": {"gl": "5103"}, "investigation_notes": "bank fee"},
    )
    assert adjusted.status_code == 201
    result = adjusted.json()
    assert result["reconciliation"]["status"] == "reconciled"
    assert result["adjustment"]["amount"] == "100.00"
    adjustment_id = result["adjustment"]["id"]

    again = api.client.post(
        f"{V1}/reconciliations/{rec['id']}/adjustments",
        json={"offset_account": {"gl": "5103"}, "investigation_notes": "again"},
    )
    assert again.status_code == 409
    assert again.json()["error"] == "reconciliation_already_closed"

    listed = api.client.get(f"{V1}/reconciliations/{rec['id']}/adjustments").json()
    assert [item["status"] for item in listed["results"]] == ["posted"]

    cancelled = api.client.post(f"{V1}/adjustments/{adjustment_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["adjustment"]["status"] == "cancelled"
    assert cancelled.json()["reconciliation"]["status"] == "unreconciled"
    assert api.client.post(f"{V1}/adjustments/{adjustment_id}/cancel").status_code == 409

    read = api.client.get(f"{V1}/reconciliations/{rec['id']}").json()
    assert read["difference"] == "-100.00"

    sheet = api.client.get(f"{V1}/reports/balance-sheet", params={"as_of": "2026-12-31"})
    assert sheet.status_code == 200
    assert sheet.json()["assets"]["total"] == "1000.00"
    assert sheet.json()["equity"]["capital"] == "1000.00"
    assert sheet.json()["is_balanced"] is True

    assert api.client.get(f"{V1}/reconciliations/999").status_code == 404


def test_revaluation_and_investment_flow(api: ApiHelper) -> None:
    api.create_account("1101", "Kas", "asset", "current", is_cash=True)
    api.create_account("3101", "Modal", "equity")
    api.create_account("1201", "Tabungan USD", "asset", "current", currency="USD")
    api.create_account(
        "1501", "Indeks", "asset", "non_current", currency="USD", is_investment=True
    )
    api.create_account("5106", "Fee", "expense")
    api.create_account("4900", "Selisih Kurs", "revenue")
    api.post_entry(simple_entry("1101", "3101", "20000000.00", posting_date="2026-01-01"))
    for day, rate in (("2026-01-10", "15000"), ("2026-01-31", "16000")):
        saved = api.client.post(
            f"{V1}/exchange-rates",
            json={"currency": "USD", "idr_per_unit": rate, "rate_date": day},
        )
        assert saved.status_code == 201
    assert api.post_entry(simple_entry("1201", "1101", "1500000.00", "2026-01-10")).status_code == 201

    preview = api.client.post(
        f"{V1}/revaluations",
        json={"as_of": "2026-01-31", "mode": "preview", "exchange_difference_account": {"gl": "4900"}},
    )
    assert preview.status_code == 200
    line = preview.json()["lines"][0]
    assert line["account"] == {"gl": "1201", "account_name": "Tabungan USD"}
    assert line["difference_idr"] == "100000.00"
    assert preview.json()["journal_entry_ids"] == []

    no_account = api.client.post(f"{V1}/revaluations", json={"as_of": "2026-01-31", "mode": "post"})
    assert no_account.status_code == 422

    posted = api.client.post(
        f"{V1}/revaluations",
        json={"as_of": "2026-01-31", "mode": "post", "exchange_difference_account": {"gl": "4900"}},
    )
    assert posted.status_code == 200
    assert len(posted.json()["journal_entry_ids"]) == 1

    # Investment: price is missing first, then saved. A duplicate price is rejected.
    purchase = {
        "posting_date": "2026-01-31",
        "investment_account": {"gl": "1501"},
        "cash_account": {"gl": "1101"},
        "fee_expense_account": {"gl": "5106"},
        "acquisition_cost": "1600000.00",
        "transaction_fee": "5000.00",
    }
    missing = api.client.post(f"{V1}/investment-purchases", json=purchase)
    assert missing.status_code == 422
    assert missing.json()["error"] == "price_or_rate_missing"

    price = {"account": {"gl": "1501"}, "unit_price": "10", "price_date": "2026-01-31"}
    assert api.client.post(f"{V1}/unit-prices", json=price).status_code == 201
    duplicate = api.client.post(f"{V1}/unit-prices", json=price)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"] == "unit_price_exists"

    bought = api.client.post(f"{V1}/investment-purchases", json=purchase)
    assert bought.status_code == 201
    assert bought.json()["units"] == "10.000000"

    bad = api.client.post(
        f"{V1}/investment-purchases", json={**purchase, "acquisition_cost": "0.00"}
    )
    assert bad.status_code == 422
    assert bad.json()["error"] == "invalid_purchase_amount"

    valuation = {
        "investment_account": {"gl": "1501"},
        "as_of": "2026-01-31",
        "mode": "preview",
        "gain_loss_account": {"gl": "4900"},
    }
    preview_v = api.client.post(f"{V1}/investment-valuations", json=valuation)
    assert preview_v.status_code == 200
    assert preview_v.json()["total_market_value"] == "1600000.00"
    assert preview_v.json()["journal_entry_id"] is None

    # Book value already equals market value, so posting writes nothing.
    post_v = api.client.post(f"{V1}/investment-valuations", json={**valuation, "mode": "post"})
    assert post_v.status_code == 200
    assert post_v.json()["journal_entry_id"] is None
