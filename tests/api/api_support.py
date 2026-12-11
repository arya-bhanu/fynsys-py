"""Shared helpers for API tests: SQLite engine, fake receipt storage, and request wrappers.

Nothing here connects to PostgreSQL, Cloudinary, or DATABASE_URL.
"""

import json
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

from fynsys_py.repositories.models import Base
from fynsys_py.services.receipt_storage import receipt_storage_unavailable

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def make_sqlite_engine() -> Engine:
    """In-memory SQLite with the schema created.

    Two settings keep SAVEPOINT working on pysqlite. The first is the recipe from
    SQLAlchemy's pysqlite notes: the driver stops issuing its own BEGIN, and
    SQLAlchemy emits it. The second registers ``btrim``, which SQLite lacks. The
    ``journal_line`` check constraint uses it. This is a test-only shim, not a
    copy of PostgreSQL behavior.
    """
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.isolation_level = None
        dbapi_connection.create_function(
            "btrim", 1, lambda text: text.strip() if text is not None else None
        )

    @event.listens_for(engine, "begin")
    def _on_begin(connection: Any) -> None:
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    return engine


class FakeReceiptStorage:
    """Stands in for Cloudinary. Records calls and can simulate an outage."""

    def __init__(self) -> None:
        self.unavailable = False
        self.uploads: list[bytes] = []
        self.destroyed: list[str] = []

    def upload(self, content: bytes) -> str:
        if self.unavailable:
            raise receipt_storage_unavailable()
        self.uploads.append(content)
        return f"fynsys/receipts/test-{len(self.uploads)}"

    def destroy(self, external_id: str) -> None:
        self.destroyed.append(external_id)


def fake_link(external_id: str, file_format: str) -> str:
    return f"https://signed.test/{external_id}.{file_format}"


class ApiHelper:
    """Wrappers around HTTP calls that many tests repeat."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def create_account(
        self,
        gl: str,
        name: str,
        account_type: str,
        classification: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        body = {
            "gl": gl,
            "account_name": name,
            "account_type": account_type,
            "classification": classification,
            **extra,
        }
        response = self.client.post("/api/v1/accounts", json=body)
        assert response.status_code == 201, response.json()
        return response.json()

    def post_entry(
        self,
        entry: dict[str, Any],
        receipt: tuple[str, bytes, str] | None = None,
    ) -> Any:
        """Post a journal entry. ``receipt`` is (filename, content, mime type)."""
        files = {"receipt": receipt} if receipt is not None else None
        return self.client.post(
            "/api/v1/journal-entries",
            data={"entry": json.dumps(entry)},
            files=files,
        )


def simple_entry(
    debit_gl: str,
    credit_gl: str,
    amount: str,
    posting_date: str = "2026-01-10",
    description: str = "test entry",
) -> dict[str, Any]:
    return {
        "posting_date": posting_date,
        "description": description,
        "lines": [
            {"side": "debit", "account": {"gl": debit_gl}, "amount": amount},
            {"side": "credit", "account": {"gl": credit_gl}, "amount": amount},
        ],
    }
