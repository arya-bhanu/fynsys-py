"""Receipt file validation rules (Requirement 10.2, 10.3, 10.4).

The checks are pure: they look only at the bytes and the filename, never at the
database or external storage. The file type comes from the file signature (magic
bytes), not from the filename extension, so a renamed file is still judged by
its real content.
"""

from __future__ import annotations

import re
from typing import Final

from fynsys_py.domain.errors import DomainError

MAX_RECEIPT_BYTES: Final[int] = 5 * 1024 * 1024
ORIGINAL_FILENAME_MAX_LENGTH: Final[int] = 255

# Format codes match the CHECK constraint on ``receipt.file_format``.
FORMAT_JPG: Final[str] = "jpg"
FORMAT_PNG: Final[str] = "png"
FORMAT_PDF: Final[str] = "pdf"

_SIGNATURES: Final[tuple[tuple[bytes, str], ...]] = (
    (b"\xff\xd8\xff", FORMAT_JPG),
    (b"\x89PNG\r\n\x1a\n", FORMAT_PNG),
    (b"%PDF-", FORMAT_PDF),
)

_PATH_SEPARATORS = re.compile(r"[\\/]")
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


def detect_receipt_format(content: bytes) -> str | None:
    """Return ``"jpg"``, ``"png"``, or ``"pdf"`` from the file signature, or ``None``."""
    for signature, file_format in _SIGNATURES:
        if content.startswith(signature):
            return file_format
    return None


def validate_receipt(content: bytes) -> str:
    """Check the size and type of a receipt file and return its format.

    The size check runs first. A file larger than 5 MB is rejected even when its
    type is valid. Exactly 5 MB is accepted.

    Raises:
        DomainError: ``receipt_too_large`` when the file is larger than 5 MB, or
            ``receipt_type_not_allowed`` when the content is not JPG, PNG, or PDF.
    """
    size = len(content)
    if size > MAX_RECEIPT_BYTES:
        raise DomainError(
            "receipt_too_large",
            "Receipt must be 5 MB or smaller.",
            {"file_bytes": size, "max_bytes": MAX_RECEIPT_BYTES},
        )

    file_format = detect_receipt_format(content)
    if file_format is None:
        raise DomainError(
            "receipt_type_not_allowed",
            "Receipt must be a JPG, PNG, or PDF file.",
            {"allowed_formats": [FORMAT_JPG, FORMAT_PNG, FORMAT_PDF]},
        )
    return file_format


def sanitize_original_filename(filename: str) -> str:
    """Keep only the base name, drop control characters, and cap the length.

    The result is stored as ``receipt.original_filename`` for display. It is never
    used as a storage path.
    """
    base = _PATH_SEPARATORS.split(filename)[-1]
    cleaned = _CONTROL_CHARACTERS.sub("", base).strip()
    return cleaned[:ORIGINAL_FILENAME_MAX_LENGTH]
