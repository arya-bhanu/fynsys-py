"""Fixtures for integration tests against the PostgreSQL database in DATABASE_URL.

Safety rules:
- The target database must have no user tables in any non-system schema. If it
  has any, the session fails before migrations run, and nothing is changed.
- Migrations run only on that empty database, through the project's Alembic
  setup (``migrations/env.py`` reads the URL from ``get_settings()``).
- At session end the schema is downgraded to base, and the empty
  ``alembic_version`` table created by this session is dropped.
- The connection string is never printed.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import ArgumentError, OperationalError
from sqlalchemy.orm import Session

from fynsys_py.config import get_settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Quoted values in driver errors can echo parts of the connection string, so they are redacted.
_QUOTED_VALUE = re.compile(r"'[^']*'")

USER_TABLES_SQL = text(
    """
    SELECT n.nspname || '.' || c.relname
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND n.nspname NOT LIKE 'pg_toast%'
    ORDER BY 1
    """
)


def alembic_config() -> Config:
    """Alembic config that points at this project's ini file and migrations."""
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    return config


def _user_table_names(connection: Connection) -> list[str]:
    return list(connection.execute(USER_TABLES_SQL).scalars())


@pytest.fixture(scope="session")
def live_engine() -> Iterator[Engine]:
    """Migrate the empty target database to head for the session, then clean it up."""
    try:
        engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    except ValidationError:
        pytest.fail("DATABASE_URL is missing or invalid in the project configuration.")
    except ArgumentError:
        pytest.fail("DATABASE_URL could not be parsed. Check its format in .env. Value not shown.")

    try:
        with engine.connect() as connection:
            existing_tables = _user_table_names(connection)
    except OperationalError as exc:
        engine.dispose()
        reason = _QUOTED_VALUE.sub("'<redacted>'", str(exc.orig))
        pytest.fail(f"PostgreSQL is not reachable through DATABASE_URL: {reason}")

    if existing_tables:
        engine.dispose()
        pytest.fail(
            f"Refusing to run: the target database already has {len(existing_tables)} "
            "user table(s). Point DATABASE_URL at an empty database. Nothing was changed."
        )

    config = alembic_config()
    command.upgrade(config, "head")
    try:
        yield engine
    finally:
        try:
            command.downgrade(config, "base")
            with engine.begin() as connection:
                leftover = [
                    name
                    for name in _user_table_names(connection)
                    if name != "public.alembic_version"
                ]
                if not leftover:
                    connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
        finally:
            engine.dispose()


@pytest.fixture(scope="session")
def alembic_cfg() -> Config:
    """Alembic config for tests that need to run migrations directly."""
    return alembic_config()


@pytest.fixture
def db(live_engine: Engine) -> Iterator[Session]:
    """A session inside a transaction that is rolled back after each test.

    Use ``session.begin_nested()`` around statements that are expected to fail,
    so the outer transaction stays usable.
    """
    connection = live_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
