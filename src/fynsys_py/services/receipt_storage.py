"""External image storage for receipt files (Requirement 10.5, 10.6).

``ReceiptStorage`` is the small interface the posting code depends on. The
Cloudinary implementation is the only one used in production. Tests pass their
own fake that implements the same two methods, so no test calls Cloudinary.

The Cloudinary SDK reads its connection from the ``CLOUDINARY_URL`` environment
variable when the ``cloudinary`` package is imported. This module never reads
or prints that value.
"""
from __future__ import annotations

import io
from typing import Final, Protocol

import cloudinary
import cloudinary.uploader
from cloudinary.exceptions import Error as CloudinaryError

from fynsys_py.domain.errors import DomainError

RECEIPT_FOLDER: Final[str] = "fynsys/receipts"
# "authenticated" assets are served only through signed URLs (Requirement 10.8).
RECEIPT_ASSET_TYPE: Final[str] = "authenticated"
# Cloudinary stores PDF files under the "image" resource type, as it does for JPG and PNG.
RECEIPT_RESOURCE_TYPE: Final[str] = "image"


class ReceiptStorage(Protocol):
    """Stores and removes receipt files in external storage."""

    def upload(self, content: bytes) -> str:
        """Store the file and return its external identifier (the public ID)."""
        ...

    def destroy(self, external_id: str) -> None:
        """Delete a previously uploaded file. Missing files are not an error."""
        ...


def receipt_storage_unavailable() -> DomainError:
    """Build the error raised when external storage cannot be reached."""
    return DomainError(
        "receipt_storage_unavailable",
        "Receipt storage is unavailable. The entry was not posted.",
    )


class CloudinaryReceiptStorage:
    """Receipt storage backed by Cloudinary's Python SDK."""

    def upload(self, content: bytes) -> str:
        """Upload an authenticated asset to ``fynsys/receipts`` and return its public ID.

        Raises:
            DomainError: ``receipt_storage_unavailable`` when the SDK call fails
                for any reason, including network errors and a missing or wrong
                ``CLOUDINARY_URL``.
        """
        try:
            result = cloudinary.uploader.upload(
                io.BytesIO(content),
                folder=RECEIPT_FOLDER,
                type=RECEIPT_ASSET_TYPE,
                resource_type=RECEIPT_RESOURCE_TYPE,
            )
        except (CloudinaryError, OSError) as exc:
            raise receipt_storage_unavailable() from exc
        return str(result["public_id"])

    def destroy(self, external_id: str) -> None:
        """Delete the asset with the given public ID.

        Raises:
            DomainError: ``receipt_storage_unavailable`` when the SDK call fails.
        """
        try:
            cloudinary.uploader.destroy(
                external_id,
                type=RECEIPT_ASSET_TYPE,
                resource_type=RECEIPT_RESOURCE_TYPE,
                invalidate=True,
            )
        except (CloudinaryError, OSError) as exc:
            raise receipt_storage_unavailable() from exc
