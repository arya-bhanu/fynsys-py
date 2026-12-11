"""Tests for the Cloudinary receipt adapter (Requirements 10.5, 10.6).

The SDK's upload and destroy functions are replaced for each test, so no request
leaves the process. The tests check the call options and how SDK failures are
mapped to ``receipt_storage_unavailable``.
"""

import cloudinary.uploader
import pytest
from cloudinary.exceptions import GeneralError

from fynsys_py.domain.errors import DomainError
from fynsys_py.services.receipt_storage import (
    RECEIPT_ASSET_TYPE,
    RECEIPT_FOLDER,
    RECEIPT_RESOURCE_TYPE,
    CloudinaryReceiptStorage,
)

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def test_upload_is_authenticated_asset_in_receipts_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict] = []

    def fake_upload(file, **options):
        calls.append({"file": file.read(), **options})
        return {"public_id": "fynsys/receipts/abc123", "resource_type": "image"}

    monkeypatch.setattr(cloudinary.uploader, "upload", fake_upload)

    external_id = CloudinaryReceiptStorage().upload(JPEG_BYTES)

    assert external_id == "fynsys/receipts/abc123"
    assert calls == [
        {
            "file": JPEG_BYTES,
            "folder": RECEIPT_FOLDER,
            "type": RECEIPT_ASSET_TYPE,
            "resource_type": RECEIPT_RESOURCE_TYPE,
        }
    ]
    assert RECEIPT_FOLDER == "fynsys/receipts"
    assert RECEIPT_ASSET_TYPE == "authenticated"


def test_upload_sdk_error_becomes_storage_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_upload(file, **options):
        raise GeneralError("Socket Error: connection refused")

    monkeypatch.setattr(cloudinary.uploader, "upload", failing_upload)

    with pytest.raises(DomainError) as exc_info:
        CloudinaryReceiptStorage().upload(JPEG_BYTES)

    assert exc_info.value.code == "receipt_storage_unavailable"


def test_upload_os_error_becomes_storage_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_upload(file, **options):
        raise ConnectionError("network is unreachable")

    monkeypatch.setattr(cloudinary.uploader, "upload", failing_upload)

    with pytest.raises(DomainError) as exc_info:
        CloudinaryReceiptStorage().upload(JPEG_BYTES)

    assert exc_info.value.code == "receipt_storage_unavailable"


def test_destroy_targets_same_asset_type_and_resource(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_destroy(public_id, **options):
        calls.append((public_id, options))
        return {"result": "ok"}

    monkeypatch.setattr(cloudinary.uploader, "destroy", fake_destroy)

    CloudinaryReceiptStorage().destroy("fynsys/receipts/abc123")

    assert calls == [
        (
            "fynsys/receipts/abc123",
            {
                "type": RECEIPT_ASSET_TYPE,
                "resource_type": RECEIPT_RESOURCE_TYPE,
                "invalidate": True,
            },
        )
    ]
