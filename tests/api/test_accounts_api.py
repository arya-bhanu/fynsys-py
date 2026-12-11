"""Account endpoints: create, search, recently used, and inline proposals (Requirements 1, 11, 12, 13)."""

from fastapi.testclient import TestClient

from api_support import ApiHelper, simple_entry


def _gls(response_json: dict) -> list[str]:
    return [item["account"]["gl"] for item in response_json["results"]]


def test_create_asset_account_returns_201_with_account_ref(api: ApiHelper) -> None:
    body = api.create_account("1101", "Kas Brimo 1", "asset", "current", is_cash=True)

    assert body["account"] == {"gl": "1101", "account_name": "Kas Brimo 1"}
    assert body["account_type"] == "asset"
    assert body["classification"] == "current"
    assert body["is_cash"] is True


def test_asset_without_classification_returns_422_envelope(client: TestClient) -> None:
    response = client.post(
        "/api/v1/accounts",
        json={"gl": "1102", "account_name": "Bank", "account_type": "asset"},
    )

    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"error", "message", "details"}
    assert body["error"] == "classification_required"


def test_expense_with_classification_returns_422(client: TestClient) -> None:
    response = client.post(
        "/api/v1/accounts",
        json={
            "gl": "5103",
            "account_name": "Makan",
            "account_type": "expense",
            "classification": "current",
        },
    )

    assert response.status_code == 422
    assert response.json()["error"] == "classification_not_allowed"


def test_duplicate_code_returns_409_and_keeps_existing_account(api: ApiHelper) -> None:
    api.create_account("5103", "Makan", "expense")

    response = api.client.post(
        "/api/v1/accounts",
        json={"gl": "5103", "account_name": "Lain", "account_type": "expense"},
    )

    assert response.status_code == 409
    assert response.json()["error"] == "account_code_exists"
    found = api.client.get("/api/v1/accounts/search", params={"q": "5103"}).json()
    assert found["results"][0]["account"]["account_name"] == "Makan"


def test_search_returns_account_ref_and_exact_code_first(api: ApiHelper) -> None:
    api.create_account("5103", "Makan", "expense")
    api.create_account("5104", "Makan Siang Kantor", "expense")
    api.create_account("9999", "Catatan 5103", "expense")

    body = api.client.get("/api/v1/accounts/search", params={"q": "5103"}).json()

    assert _gls(body) == ["5103", "9999"]
    assert body["results"][0]["account"] == {"gl": "5103", "account_name": "Makan"}


def test_search_is_case_insensitive_on_name(api: ApiHelper) -> None:
    api.create_account("5103", "Makan", "expense")

    body = api.client.get("/api/v1/accounts/search", params={"q": "MAKAN"}).json()

    assert _gls(body) == ["5103"]


def test_search_treats_percent_and_underscore_as_plain_text(api: ApiHelper) -> None:
    api.create_account("5103", "Makan 100%", "expense")
    api.create_account("5104", "Makan Biasa", "expense")
    api.create_account("5105", "Bensin_A", "expense")

    percent = api.client.get("/api/v1/accounts/search", params={"q": "%"}).json()
    underscore = api.client.get("/api/v1/accounts/search", params={"q": "_"}).json()

    assert _gls(percent) == ["5103"]
    assert _gls(underscore) == ["5105"]


def test_cash_only_returns_only_cash_accounts(api: ApiHelper) -> None:
    api.create_account("1101", "Kas Brimo 1", "asset", "current", is_cash=True)
    api.create_account("1102", "Bank Lain", "asset", "current")

    cash = api.client.get(
        "/api/v1/accounts/search", params={"q": "a", "cash_only": "true"}
    ).json()
    everything = api.client.get("/api/v1/accounts/search", params={"q": "a"}).json()

    assert _gls(cash) == ["1101"]
    assert sorted(_gls(everything)) == ["1101", "1102"]


def test_empty_query_returns_recently_used_accounts(api: ApiHelper) -> None:
    api.create_account("1101", "Kas Brimo 1", "asset", "current", is_cash=True)
    api.create_account("5103", "Makan", "expense")
    api.create_account("5104", "Unused", "expense")
    api.post_entry(simple_entry("5103", "1101", "12000.00", posting_date="2026-01-10"))

    recent = api.client.get("/api/v1/accounts/search", params={"q": ""}).json()
    listed = api.client.get("/api/v1/accounts/recent").json()

    assert sorted(_gls(recent)) == ["1101", "5103"]
    assert sorted(_gls(listed)) == ["1101", "5103"]


def test_zero_limit_returns_422_validation_error(client: TestClient) -> None:
    response = client.get("/api/v1/accounts/search", params={"q": "a", "limit": 0})

    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_propose_returns_next_unused_code_and_writes_nothing(api: ApiHelper) -> None:
    api.create_account("5000", "Lain", "expense")

    response = api.client.post(
        "/api/v1/account-proposals", json={"name": "Minum", "account_type": "expense"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["account"] == {"gl": "5001", "account_name": "Minum"}
    assert body["requires_classification"] is False
    assert body["existing_account"] is None
    assert _gls(api.client.get("/api/v1/accounts/search", params={"q": "Minum"}).json()) == []


def test_propose_matching_name_returns_existing_account(api: ApiHelper) -> None:
    api.create_account("5103", "Makan", "expense")

    body = api.client.post(
        "/api/v1/account-proposals", json={"name": "  makan ", "account_type": "expense"}
    ).json()

    assert body["existing_account"] == {"gl": "5103", "account_name": "Makan"}


def test_propose_asset_requires_classification(api: ApiHelper) -> None:
    body = api.client.post(
        "/api/v1/account-proposals", json={"name": "Deposito", "account_type": "asset"}
    ).json()

    assert body["requires_classification"] is True
    assert body["account"]["gl"] == "1000"


def test_propose_blank_name_returns_422(client: TestClient) -> None:
    response = client.post(
        "/api/v1/account-proposals", json={"name": "   ", "account_type": "expense"}
    )

    assert response.status_code == 422
    assert response.json()["error"] == "account_name_required"
