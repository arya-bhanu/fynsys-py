from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables.

    The PostgreSQL URL comes from the DATABASE_URL environment variable, for
    example ``postgresql+psycopg://user:password@host:5432/dbname``.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings. Reads the environment on first call only."""
    return Settings()
