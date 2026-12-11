"""Tests for posting an entry with a receipt (Requirements 10.1 to 10.6).

These run on in-memory SQLite with the real ORM tables. The external storage is a
fake that implements the ``ReceiptStorage`` protocol, so no test calls Cloudinary.
Every rejection test checks that nothing was uploaded or written.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput, UnbalancedEntryError
from fynsys_py.repositories.models import (
    Account,
    Base,
    JournalEntry,
    JournalLine,
    Receipt,
)
from fynsys_py.services import receipts as receipts_service
from fynsys_py.services.receipts import ReceiptUpload, post_entry_with_receipt
from fynsys_py.services.receipt_storage import receipt_storage_unavailable

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 1024
OVERSIZED_BYTES = b"\xff\xd8\xff" + b"\x00" * (5 * 1024 * 1024)
GIF_BYTES = b"GIF89a" + b"\x00" * 64

BALANCED_LINES = [
    LineInput("5103", "debit", Decimal("12000.00")),
    LineInput("1101", "credit", Decimal("12000.00")),
]


class FakeStorage:
    """In-memory ``ReceiptStorage``. Records calls and can simulate failures."""

    def __init__(self, *, fail_upload: bool = False, fail_destroy: bool = False) -> None:
        self.fail_upload = fail_upload
        self.fail_destroy = fail_destroy
        self.uploaded: list[bytes] = []
        self.destroyed: list[str] = []

    def upload(self, content: bytes) -> str:
        if self.fail_upload:
            raise receipt_storage_unavailable()
        self.uploaded.append(content)
        return f"fynsys/receipts/asset{len(self.uploaded)}"

    def destroy(self, external_id: str) -> None:
        if self.fail_destroy:
            raise RuntimeError("storage is down during cleanup")
        self.destroyed.append(external_id)


def _sqlite_btrim(value):
    # SQLite lacks PostgreSQL's btrim, which the journal_line CHECK constraint uses.
    return None if value is None else value.strip(" ")


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _configure_connection(dbapi_connection, _record):
        dbapi_connection.create_function("btrim", 1, _sqlite_btrim)
        # pysqlite must not open transactions implicitly. Otherwise the RELEASE of
        # the savepoint in post_journal_entry commits the entry early, and a later
        # rollback cannot undo it. PostgreSQL does not have this problem.
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _emit_begin(conn):
        conn.exec_driver_sql("BEGIN")

    Base.metadata.create_all(
        engine,
        tables=[
            Account.__table__,
            JournalEntry.__table__,
            JournalLine.__table__,
            Receipt.__table__,
        ],
    )
    with Session(engine) as s:
        s.add_all(
            [
                Account(
                    code="1101",
                    name="Bank BCA",
                    account_type="asset",
                    classification="current",
                    is_cash=True,
                ),
                Account(code="5103", name="Makan", account_type="expense"),
            ]
        )
        s.commit()
        yield s
    engine.dispose()


def _count(session: Session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def _assert_nothing_written(session: Session) -> None:
    assert _count(session, JournalEntry) == 0
    assert _count(session, JournalLine) == 0
    assert _count(session, Receipt) == 0


def test_entry_with_receipt_is_saved_with_external_id(session: Session) -> None:
    storage = FakeStorage()

    entry = post_entry_with_receipt(
        session,
        posting_date=date(2026, 3, 1),
        description="Makan siang",
        lines=BALANCED_LINES,
        receipt=ReceiptUpload(JPEG_BYTES, "struk.jpg"),
        storage=storage,
    )

    assert storage.uploaded == [JPEG_BYTES]
    assert storage.destroyed == []
    stored = session.scalars(select(Receipt)).one()
    assert stored.journal_entry_id == entry.id
    assert stored.external_id == "fynsys/receipts/asset1"
    assert stored.file_format == "jpg"
    assert stored.file_bytes == len(JPEG_BYTES)
    assert stored.original_filename == "struk.jpg"
    assert _count(session, JournalLine) == 2


def test_entry_without_receipt_posts_without_upload(session: Session) -> None:
    storage = FakeStorage()

    entry = post_entry_with_receipt(
        session,
        posting_date=date(2026, 3, 1),
        description="Makan siang",
        lines=BALANCED_LINES,
        receipt=None,
        storage=storage,
    )

    assert entry.id is not None
    assert storage.uploaded == []
    assert _count(session, Receipt) == 0
    assert _count(session, JournalLine) == 2


@pytest.mark.parametrize(
    ("content", "expected_code"),
    [
        (GIF_BYTES, "receipt_type_not_allowed"),
        (OVERSIZED_BYTES, "receipt_too_large"),
    ],
)
def test_invalid_receipt_is_rejected_before_upload(
    session: Session, content: bytes, expected_code: str
) -> None:
    storage = FakeStorage()

    with pytest.raises(DomainError) as exc_info:
        post_entry_with_receipt(
            session,
            posting_date=date(2026, 3, 1),
            description="Makan siang",
            lines=BALANCED_LINES,
            receipt=ReceiptUpload(content, "struk.bin"),
            storage=storage,
        )

    assert exc_info.value.code == expected_code
    assert storage.uploaded == []
    _assert_nothing_written(session)


def test_unbalanced_entry_with_receipt_is_rejected_before_upload(session: Session) -> None:
    storage = FakeStorage()
    lines = [
        LineInput("5103", "debit", Decimal("12000.00")),
        LineInput("1101", "credit", Decimal("11000.00")),
    ]

    with pytest.raises(UnbalancedEntryError):
        post_entry_with_receipt(
            session,
            posting_date=date(2026, 3, 1),
            description="Tidak seimbang",
            lines=lines,
            receipt=ReceiptUpload(JPEG_BYTES, "struk.jpg"),
            storage=storage,
        )

    assert storage.uploaded == []
    _assert_nothing_written(session)


def test_storage_unavailable_rejects_posting(session: Session) -> None:
    storage = FakeStorage(fail_upload=True)

    with pytest.raises(DomainError) as exc_info:
        post_entry_with_receipt(
            session,
            posting_date=date(2026, 3, 1),
            description="Makan siang",
            lines=BALANCED_LINES,
            receipt=ReceiptUpload(JPEG_BYTES, "struk.jpg"),
            storage=storage,
        )

    assert exc_info.value.code == "receipt_storage_unavailable"
    assert storage.destroyed == []
    _assert_nothing_written(session)


def test_database_failure_after_upload_destroys_asset(session: Session) -> None:
    storage = FakeStorage()
    lines = [
        LineInput("5103", "debit", Decimal("12000.00")),
        LineInput("9999", "credit", Decimal("12000.00")),  # no such account
    ]

    with pytest.raises(DomainError) as exc_info:
        post_entry_with_receipt(
            session,
            posting_date=date(2026, 3, 1),
            description="Akun tidak ada",
            lines=lines,
            receipt=ReceiptUpload(JPEG_BYTES, "struk.jpg"),
            storage=storage,
        )

    assert exc_info.value.code == "account_not_found"
    assert storage.uploaded == [JPEG_BYTES]
    assert storage.destroyed == ["fynsys/receipts/asset1"]
    _assert_nothing_written(session)


def test_receipt_insert_failure_rolls_back_entry_and_destroys_asset(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = FakeStorage()

    def fail_attach(*_args, **_kwargs):
        raise RuntimeError("database write failed")

    monkeypatch.setattr(receipts_service, "attach_receipt", fail_attach)

    with pytest.raises(RuntimeError, match="database write failed"):
        post_entry_with_receipt(
            session,
            posting_date=date(2026, 3, 1),
            description="Makan siang",
            lines=BALANCED_LINES,
            receipt=ReceiptUpload(JPEG_BYTES, "struk.jpg"),
            storage=storage,
        )

    assert storage.destroyed == ["fynsys/receipts/asset1"]
    _assert_nothing_written(session)


def test_failed_cleanup_still_raises_original_error(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = FakeStorage(fail_destroy=True)

    def fail_attach(*_args, **_kwargs):
        raise RuntimeError("database write failed")

    monkeypatch.setattr(receipts_service, "attach_receipt", fail_attach)

    with pytest.raises(RuntimeError, match="database write failed"):
        post_entry_with_receipt(
            session,
            posting_date=date(2026, 3, 1),
            description="Makan siang",
            lines=BALANCED_LINES,
            receipt=ReceiptUpload(JPEG_BYTES, "struk.jpg"),
            storage=storage,
        )

    _assert_nothing_written(session)
