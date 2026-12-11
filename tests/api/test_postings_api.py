"""Journal entry endpoints: form posting, receipts, and inline accounts (Requirements 2, 3, 7, 10, 11)."""

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from api_support import PNG_BYTES, ApiHelper, FakeReceiptStorage, simple_entry
from fynsys_py.domain.receipts import MAX_RECEIPT_BYTES
from fynsys_py.services.currency import save_exchange_rate


def _seed_accounts(api: ApiHelper) -> None:
    api.create_account("1101", "Kas Brimo 1", "asset", "current", is_cash=True)
    api.create_account("1201", "Tabungan Valas", "asset", "current", currency="USD")
    api.create_account("4101", "Gaji", "revenue")
    api.create_account("5103", "Makan", "expense")


def test_balanced_entry_returns_201_with_account_refs(api: ApiHelper) -> None:
    _seed_accounts(api)

    response = api.post_entry(simple_entry("5103", "1101", "12000.00"))

    assert response.status_code == 201
    body = response.json()
    assert body["posting_date"] == "2026-01-10"
    assert body["receipt"] is None
    debit, credit = body["lines"]
    assert debit["side"] == "debit"
    assert debit["account"] == {"gl": "5103", "account_name": "Makan"}
    assert debit["amount"] == "12000.00"
    assert debit["classification"] is None
    assert credit["side"] == "credit"
    assert credit["classification"] == "current"


def test_get_entry_returns_the_posted_entry(api: ApiHelper) -> None:
    _seed_accounts(api)
    posted = api.post_entry(simple_entry("5103", "1101", "12000.00")).json()

    response = api.client.get(f"/api/v1/journal-entries/{posted['id']}")

    assert response.status_code == 200
    assert response.json() == posted


def test_get_unknown_entry_returns_404_envelope(api: ApiHelper) -> None:
    response = api.client.get("/api/v1/journal-entries/999")

    assert response.status_code == 404
    body = response.json()
    assert body["error"] == "journal_entry_not_found"
    assert body["details"] == {"id": 999}


def test_unbalanced_entry_returns_422_with_difference(api: ApiHelper) -> None:
    _seed_accounts(api)
    entry = {
        "posting_date": "2026-01-10",
        "description": "tidak seimbang",
        "lines": [
            {"side": "debit", "account": {"gl": "5103"}, "amount": "12000.00"},
            {"side": "credit", "account": {"gl": "1101"}, "amount": "10000.00"},
        ],
    }

    response = api.post_entry(entry)

    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "unbalanced_entry"
    assert body["details"] == {"difference": "2000.00"}


def test_zero_amount_returns_422_amount_must_be_positive(api: ApiHelper) -> None:
    _seed_accounts(api)

    response = api.post_entry(simple_entry("5103", "1101", "0"))

    assert response.status_code == 422
    assert response.json()["error"] == "amount_must_be_positive"


def test_numeric_amount_is_rejected_because_money_is_a_string(api: ApiHelper) -> None:
    _seed_accounts(api)
    entry = simple_entry("5103", "1101", "12000.00")
    entry["lines"][0]["amount"] = 12000.0

    response = api.post_entry(entry)

    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "invalid_journal_form"
    assert body["details"]["errors"][0]["line"] == 1
    assert body["details"]["errors"][0]["field"] == "amount"


def test_amount_with_thousands_separator_is_rejected(api: ApiHelper) -> None:
    _seed_accounts(api)

    response = api.post_entry(simple_entry("5103", "1101", "12,000.00"))

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_journal_form"


def test_invalid_json_entry_returns_422(api: ApiHelper) -> None:
    response = api.client.post("/api/v1/journal-entries", data={"entry": "{not json"})

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_journal_form"


def test_missing_entry_part_returns_validation_error(api: ApiHelper) -> None:
    response = api.client.post("/api/v1/journal-entries", data={})

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_override_on_account_without_permission_is_rejected(api: ApiHelper) -> None:
    _seed_accounts(api)
    entry = simple_entry("5103", "1101", "12000.00")
    entry["lines"][1]["classification_override"] = "non_current"
    entry["lines"][1]["override_reason"] = "alasan"

    response = api.post_entry(entry)

    assert response.status_code == 422
    assert response.json()["error"] == "override_not_allowed"


def test_foreign_account_without_rate_is_rejected(api: ApiHelper) -> None:
    _seed_accounts(api)

    response = api.post_entry(simple_entry("1201", "4101", "15000.00"))

    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "exchange_rate_missing"
    assert body["details"] == {"currency": "USD", "rate_date": "2026-01-10"}


def test_foreign_account_line_stores_foreign_amount_and_rate(
    api: ApiHelper, db_session: Session
) -> None:
    _seed_accounts(api)
    save_exchange_rate(db_session, "USD", Decimal("15000"), date(2026, 1, 10))
    db_session.commit()

    response = api.post_entry(simple_entry("1201", "4101", "15000.00"))

    assert response.status_code == 201
    debit = response.json()["lines"][0]
    assert debit["account"]["gl"] == "1201"
    assert debit["foreign_amount"] == "1.000000"
    assert debit["exchange_rate"] == "15000.000000"


def test_receipt_is_stored_and_returned_with_signed_link(
    api: ApiHelper, storage: FakeReceiptStorage
) -> None:
    _seed_accounts(api)

    response = api.post_entry(
        simple_entry("5103", "1101", "12000.00"),
        receipt=("struk.png", PNG_BYTES, "image/png"),
    )

    assert response.status_code == 201
    receipt = response.json()["receipt"]
    assert receipt["file_format"] == "png"
    assert receipt["file_bytes"] == len(PNG_BYTES)
    assert receipt["view_url"].startswith("https://signed.test/fynsys/receipts/test-1.png")
    assert storage.uploads == [PNG_BYTES]
    entry_id = response.json()["id"]
    assert api.client.get(f"/api/v1/journal-entries/{entry_id}").json()["receipt"] == receipt


def test_receipt_over_5mb_is_rejected_and_nothing_is_posted(
    api: ApiHelper, storage: FakeReceiptStorage
) -> None:
    _seed_accounts(api)
    oversized = PNG_BYTES + b"\x00" * MAX_RECEIPT_BYTES

    response = api.post_entry(
        simple_entry("5103", "1101", "12000.00"),
        receipt=("besar.png", oversized, "image/png"),
    )

    assert response.status_code == 422
    assert response.json()["error"] == "receipt_too_large"
    assert storage.uploads == []
    assert api.client.get("/api/v1/journal-entries/1").status_code == 404


def test_receipt_with_wrong_content_is_rejected(api: ApiHelper, storage: FakeReceiptStorage) -> None:
    _seed_accounts(api)

    response = api.post_entry(
        simple_entry("5103", "1101", "12000.00"),
        receipt=("struk.png", b"GIF89a" + b"\x00" * 20, "image/png"),
    )

    assert response.status_code == 422
    assert response.json()["error"] == "receipt_type_not_allowed"
    assert storage.uploads == []


def test_storage_outage_returns_503_and_posts_no_line(
    api: ApiHelper, storage: FakeReceiptStorage
) -> None:
    _seed_accounts(api)
    storage.unavailable = True

    response = api.post_entry(
        simple_entry("5103", "1101", "12000.00"),
        receipt=("struk.png", PNG_BYTES, "image/png"),
    )

    assert response.status_code == 503
    assert response.json()["error"] == "receipt_storage_unavailable"
    assert api.client.get("/api/v1/journal-entries/1").status_code == 404


def test_new_account_without_confirmation_is_rejected_and_nothing_written(api: ApiHelper) -> None:
    _seed_accounts(api)
    entry = simple_entry("5000", "1101", "8000.00")
    entry["new_accounts"] = [
        {
            "proposed_gl": "5000",
            "account_name": "Minum",
            "account_type": "expense",
            "confirmed": False,
        }
    ]

    response = api.post_entry(entry)

    assert response.status_code == 409
    assert response.json()["error"] == "new_account_not_confirmed"
    assert api.client.get("/api/v1/accounts/search", params={"q": "Minum"}).json()["results"] == []


def test_confirmed_new_account_is_created_and_entry_posted(api: ApiHelper) -> None:
    _seed_accounts(api)
    proposal = api.client.post(
        "/api/v1/account-proposals", json={"name": "Minum", "account_type": "expense"}
    ).json()
    code = proposal["account"]["gl"]
    entry = simple_entry(code, "1101", "8000.00")
    entry["new_accounts"] = [
        {
            "proposed_gl": code,
            "account_name": "Minum",
            "account_type": "expense",
            "confirmed": True,
        }
    ]

    response = api.post_entry(entry)

    assert response.status_code == 201
    assert response.json()["lines"][0]["account"] == {"gl": code, "account_name": "Minum"}
    found = api.client.get("/api/v1/accounts/search", params={"q": "Minum"}).json()
    assert [item["account"]["gl"] for item in found["results"]] == [code]


def test_new_asset_without_classification_is_rejected_and_nothing_written(api: ApiHelper) -> None:
    _seed_accounts(api)
    entry = simple_entry("1000", "1101", "500000.00")
    entry["new_accounts"] = [
        {
            "proposed_gl": "1000",
            "account_name": "Deposito",
            "account_type": "asset",
            "confirmed": True,
        }
    ]

    response = api.post_entry(entry)

    assert response.status_code == 422
    assert response.json()["error"] == "classification_required"
    assert api.client.get("/api/v1/accounts/search", params={"q": "Deposito"}).json()["results"] == []


def test_taken_proposed_code_returns_409_with_fresh_proposal(api: ApiHelper) -> None:
    _seed_accounts(api)
    proposal = api.client.post(
        "/api/v1/account-proposals", json={"name": "Minum", "account_type": "expense"}
    ).json()
    code = proposal["account"]["gl"]
    api.create_account(code, "Lain", "expense")
    entry = simple_entry(code, "1101", "8000.00")
    entry["new_accounts"] = [
        {
            "proposed_gl": code,
            "account_name": "Minum",
            "account_type": "expense",
            "confirmed": True,
        }
    ]

    response = api.post_entry(entry)

    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "proposed_code_taken"
    fresh = body["details"]["new_proposal"]
    assert fresh["account"]["gl"] == "5001"
    assert fresh["account"]["account_name"] == "Minum"
    assert fresh["account_type"] == "expense"


def test_receipt_with_new_accounts_is_rejected_until_supported(
    api: ApiHelper, storage: FakeReceiptStorage
) -> None:
    _seed_accounts(api)
    entry = simple_entry("5000", "1101", "8000.00")
    entry["new_accounts"] = [
        {
            "proposed_gl": "5000",
            "account_name": "Minum",
            "account_type": "expense",
            "confirmed": True,
        }
    ]

    response = api.post_entry(entry, receipt=("struk.png", PNG_BYTES, "image/png"))

    assert response.status_code == 422
    assert response.json()["error"] == "receipt_with_new_accounts_unsupported"
    assert storage.uploads == []


def test_unknown_account_code_returns_422(api: ApiHelper) -> None:
    _seed_accounts(api)

    response = api.post_entry(simple_entry("9999", "1101", "100.00"))

    assert response.status_code == 422
    assert response.json()["error"] == "account_not_found"

