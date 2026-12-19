"""
settings.py - reads the backend's configuration from the environment / .env file.

Why this file exists:
- Every setting the app needs is declared once, with its type.
- Required values that are missing stop the app at startup with a clear error.
- The database URL is converted to use the async driver (asyncpg).
Other files never read .env directly; they call get_settings().
"""
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Where to read values from. Names match case-insensitively,
    # so DATABASE_URL in .env fills database_url here.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # unknown lines in .env are ignored, not errors
    )

    # Required: min_length=1 means an empty value counts as missing.
    database_url: str = Field(min_length=1)
    supabase_url: str = Field(min_length=1)
    supabase_secret_key: str = Field(min_length=1)

    # Optional for now: only needed from (YouTube ingestion) onwards.
    youtube_api_key: str = ""
    supadata_api_key: str = ""
    tavily_api_key: str = ""      # web search (provider chosen in config/limits.yaml); empty = not configured
    serper_api_key: str = ""

    # Temporary until sign-in: roadmaps are owned by this Supabase test user.
    dev_user_id: str = ""

    allowed_origins: str = "http://localhost:3000"

    @field_validator("database_url")
    @classmethod
    def use_async_driver(cls, value: str) -> str:
        """Supabase gives postgresql://...; SQLAlchemy's async mode needs postgresql+asyncpg://..."""
        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+asyncpg://" + value[len(prefix):]
        return value

    @property
    def allowed_origins_list(self) -> list[str]:
        """'a.com, b.com' -> ['a.com', 'b.com'] for the CORS middleware."""
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    """Build Settings once and reuse it (reading .env on every call would be wasteful)."""
    return Settings()