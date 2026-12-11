"""Tests for attaching a receipt to a journal entry (Requirements 10.1, 10.5).

These run against in-memory SQLite. The Receipt model and its constraints are
the same ones the PostgreSQL schema uses.
"""

from collections.abc import Iterator
from datetime import date

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Base, JournalEntry, Receipt
from fynsys_py.services.receipts import attach_receipt

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 1024
PDF_BYTES = b"%PDF-1.7\n" + b"\x00" * 1024


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite:///:memory:")
    # Only the two tables this service touches. The full schema uses PostgreSQL-only
    # check constraints (btrim), which SQLite cannot create.
    Base.metadata.create_all(engine, tables=[JournalEntry.__table__, Receipt.__table__])
    session = Session(engine)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _add_entry(session: Session) -> JournalEntry:
    entry = JournalEntry(posting_date=date(2026, 12, 11), description="Minum es teh")
    session.add(entry)
    session.flush()
    return entry


def test_attach_stores_receipt_metadata(session: Session) -> None:
    entry = _add_entry(session)

    attach_receipt(
        session,
        entry,
        content=JPEG_BYTES,
        original_filename="struk-minum.jpg",
        external_id="fynsys/receipts/abc123",
    )
    session.commit()

    stored = session.scalars(select(Receipt)).one()
    assert stored.journal_entry_id == entry.id
    assert stored.external_id == "fynsys/receipts/abc123"
    assert stored.file_format == "jpg"
    assert stored.file_bytes == len(JPEG_BYTES)
    assert stored.original_filename == "struk-minum.jpg"
    assert stored.uploaded_at is not None


def test_attach_detects_pdf_by_content_not_extension(session: Session) -> None:
    entry = _add_entry(session)

    receipt = attach_receipt(
        session,
        entry,
        content=PDF_BYTES,
        original_filename="scan.jpg",
        external_id="fynsys/receipts/pdf1",
    )

    assert receipt.file_format == "pdf"


def test_attach_does_not_commit(session: Session) -> None:
    entry = _add_entry(session)
    session.commit()

    attach_receipt(
        session,
        entry,
        content=JPEG_BYTES,
        original_filename="struk.jpg",
        external_id="fynsys/receipts/uncommitted",
    )
    session.rollback()

    assert session.scalars(select(Receipt)).all() == []
    assert session.scalars(select(JournalEntry)).one().id == entry.id


def test_rejected_file_adds_nothing_to_session(session: Session) -> None:
    entry = _add_entry(session)
    session.commit()

    with pytest.raises(DomainError) as exc_info:
        attach_receipt(
            session,
            entry,
            content=b"GIF89a" + b"\x00" * 64,
            original_filename="struk.gif",
            external_id="fynsys/receipts/bad",
        )

    assert exc_info.value.code == "receipt_type_not_allowed"
    assert len(session.new) == 0
    assert session.scalars(select(Receipt)).all() == []


def test_second_receipt_for_same_entry_is_rejected(session: Session) -> None:
    entry = _add_entry(session)
    attach_receipt(
        session,
        entry,
        content=JPEG_BYTES,
        original_filename="first.jpg",
        external_id="fynsys/receipts/first",
    )
    session.commit()

    with pytest.raises(IntegrityError):
        attach_receipt(
            session,
            entry,
            content=PDF_BYTES,
            original_filename="second.pdf",
            external_id="fynsys/receipts/second",
        )
    session.rollback()

    assert len(session.scalars(select(Receipt)).all()) == 1
