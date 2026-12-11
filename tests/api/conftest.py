"""Fixtures for API tests. Each test gets a fresh in-memory SQLite database.

The production dependencies (session, receipt storage, receipt links) are replaced
with ``app.dependency_overrides``, so no test reads DATABASE_URL or calls Cloudinary.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from api_support import ApiHelper, FakeReceiptStorage, fake_link, make_sqlite_engine
from fynsys_py.api.app import create_app
from fynsys_py.api.deps import get_receipt_link_builder, get_receipt_storage, get_session


@pytest.fixture
def sqlite_engine() -> Iterator[Engine]:
    engine = make_sqlite_engine()
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def session_factory(sqlite_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=sqlite_engine)


@pytest.fixture
def storage() -> FakeReceiptStorage:
    return FakeReceiptStorage()


@pytest.fixture
def client(
    session_factory: sessionmaker[Session], storage: FakeReceiptStorage
) -> Iterator[TestClient]:
    app = create_app()

    def _session() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_receipt_storage] = lambda: storage
    app.dependency_overrides[get_receipt_link_builder] = lambda: fake_link
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def api(client: TestClient) -> ApiHelper:
    return ApiHelper(client)


@pytest.fixture
def db_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """A session for test setup that needs a service call, such as saving an exchange rate."""
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
