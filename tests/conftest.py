"""Shared fixtures. Database tests run against a real PostgreSQL test container."""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session
from testcontainers.postgres import PostgresContainer

from fynsys_py.repositories.models import Base


@pytest.fixture(scope="session")
def pg_engine() -> Iterator[Engine]:
    """Start one PostgreSQL container for the test session and create the schema."""
    with PostgresContainer("postgres:16", driver="psycopg") as container:
        engine = create_engine(container.get_connection_url())
        Base.metadata.create_all(engine)
        try:
            yield engine
        finally:
            engine.dispose()


@pytest.fixture
def db_session(pg_engine: Engine) -> Iterator[Session]:
    """A session whose uncommitted work is rolled back after each test."""
    session = Session(pg_engine)
    try:
        yield session
    finally:
        session.rollback()
        session.close()
