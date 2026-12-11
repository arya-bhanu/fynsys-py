"""Unit tests for receipt file validation (Requirements 10.2, 10.3, 10.4)."""

import pytest

from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.receipts import (
    MAX_RECEIPT_BYTES,
    detect_receipt_format,
    sanitize_original_filename,
    validate_receipt,
)

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 16
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
PDF_BYTES = b"%PDF-1.7\n" + b"\x00" * 16


def test_detects_jpeg_png_and_pdf_by_signature() -> None:
    assert detect_receipt_format(JPEG_BYTES) == "jpg"
    assert detect_receipt_format(PNG_BYTES) == "png"
    assert detect_receipt_format(PDF_BYTES) == "pdf"


def test_rejects_unknown_content() -> None:
    assert detect_receipt_format(b"GIF89a....") is None
    assert detect_receipt_format(b"") is None


def test_validate_returns_format_for_allowed_types() -> None:
    assert validate_receipt(JPEG_BYTES) == "jpg"
    assert validate_receipt(PNG_BYTES) == "png"
    assert validate_receipt(PDF_BYTES) == "pdf"


def test_validate_rejects_disallowed_type_with_code() -> None:
    with pytest.raises(DomainError) as exc_info:
        validate_receipt(b"GIF89a" + b"\x00" * 16)

    assert exc_info.value.code == "receipt_type_not_allowed"


def test_validate_rejects_empty_file_as_wrong_type() -> None:
    with pytest.raises(DomainError) as exc_info:
        validate_receipt(b"")

    assert exc_info.value.code == "receipt_type_not_allowed"


def test_accepts_file_of_exactly_five_megabytes() -> None:
    content = JPEG_BYTES + b"\x00" * (MAX_RECEIPT_BYTES - len(JPEG_BYTES))

    assert len(content) == 5 * 1024 * 1024
    assert validate_receipt(content) == "jpg"


def test_rejects_file_one_byte_over_five_megabytes() -> None:
    content = JPEG_BYTES + b"\x00" * (MAX_RECEIPT_BYTES - len(JPEG_BYTES) + 1)

    with pytest.raises(DomainError) as exc_info:
        validate_receipt(content)

    assert exc_info.value.code == "receipt_too_large"
    assert exc_info.value.details == {
        "file_bytes": MAX_RECEIPT_BYTES + 1,
        "max_bytes": MAX_RECEIPT_BYTES,
    }


def test_size_is_checked_before_type() -> None:
    oversized_unknown = b"GIF89a" + b"\x00" * MAX_RECEIPT_BYTES

    with pytest.raises(DomainError) as exc_info:
        validate_receipt(oversized_unknown)

    assert exc_info.value.code == "receipt_too_large"


def test_sanitize_keeps_base_name_only() -> None:
    assert sanitize_original_filename("../../etc/struk.jpg") == "struk.jpg"
    assert sanitize_original_filename(r"C:\Users\me\struk.png") == "struk.png"


def test_sanitize_strips_control_characters_and_spaces() -> None:
    assert sanitize_original_filename("  struk\x00\n.pdf  ") == "struk.pdf"


def test_sanitize_caps_length_at_255() -> None:
    assert len(sanitize_original_filename("a" * 300 + ".pdf")) == 255
