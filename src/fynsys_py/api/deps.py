"""FastAPI dependencies: database session, receipt storage, and receipt links.

Nothing here connects at import time. The engine is created on the first request,
so ``create_app()`` and the test suite run without a database. Tests replace these
functions with ``app.dependency_overrides``.
"""

from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from fynsys_py.api.receipt_links import ReceiptLinkBuilder, signed_receipt_url
from fynsys_py.config import get_settings
from fynsys_py.services.receipt_storage import CloudinaryReceiptStorage, ReceiptStorage


@lru_cache(maxsize=1)
def session_factory() -> sessionmaker[Session]:
    """Build the session factory on first use. Reads DATABASE_URL then."""
    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    return sessionmaker(bind=engine)


def get_session() -> Iterator[Session]:
    """Yield one session per request. Uncommitted work is rolled back on close."""
    session = session_factory()()
    try:
        yield session
    finally:
        session.close()


def get_receipt_storage() -> ReceiptStorage:
    """Return the Cloudinary storage used in production."""
    return CloudinaryReceiptStorage()


def get_receipt_link_builder() -> ReceiptLinkBuilder:
    """Return the function that signs receipt links."""
    return signed_receipt_url


SessionDep = Annotated[Session, Depends(get_session)]
StorageDep = Annotated[ReceiptStorage, Depends(get_receipt_storage)]
LinkBuilderDep = Annotated[ReceiptLinkBuilder, Depends(get_receipt_link_builder)]
