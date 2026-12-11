"""Signed, short-lived links to receipt files in Cloudinary (Requirement 10.8).

The link is signed locally with the Cloudinary API secret, so building it does
not call the network. Only the original file is served. No transformation is
requested, which keeps the free-plan credit pool in mind (design, Receipt Attachment).
"""

import logging
import time
from collections.abc import Callable

import cloudinary.utils

from fynsys_py.services.receipt_storage import RECEIPT_ASSET_TYPE, RECEIPT_RESOURCE_TYPE

logger = logging.getLogger(__name__)

RECEIPT_LINK_TTL_SECONDS = 300

# Takes (external_id, file_format) and returns a URL, or None when signing fails.
ReceiptLinkBuilder = Callable[[str, str], str | None]


def signed_receipt_url(external_id: str, file_format: str) -> str | None:
    """Return a signed download URL for a receipt, valid for five minutes.

    Returns None when Cloudinary is not configured. The posted entry stays
    valid, and the response carries no link. The exception message is not
    logged because it can include configuration values.
    """
    expires_at = int(time.time()) + RECEIPT_LINK_TTL_SECONDS
    try:
        return cloudinary.utils.private_download_url(
            external_id,
            file_format,
            type=RECEIPT_ASSET_TYPE,
            resource_type=RECEIPT_RESOURCE_TYPE,
            expires_at=expires_at,
        )
    except Exception as exc:
        logger.warning("Could not sign a receipt link (%s).", type(exc).__name__)
        return None
