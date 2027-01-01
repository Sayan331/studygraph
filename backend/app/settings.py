"""Load application settings from the environment."""
from functools import lru_cache
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PLANNING_DEADLINE_SECONDS = 900
NEW_PLANNER_DEADLINE_SECONDS = 1800


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,  # Never include settings or secrets in startup errors.
    )

    database_url: str = Field(min_length=1)
    supabase_url: str = Field(min_length=1)
    supabase_secret_key: str = ""

    youtube_api_key: str = ""
    supadata_api_key: str = ""
    tavily_api_key: str = ""
    serper_api_key: str = ""

    # Default to production when the environment is unset.
    app_env: Literal["local", "production"] = "production"

    # The development bypass is available only in local mode.
    dev_user_id: str = ""
    allow_dev_bypass: bool = False

    # Local startup skips job recovery to avoid interrupting live work.
    sweep_interrupted_jobs: bool = False

    allowed_origins: str = "http://localhost:3000"

    # An empty invite list blocks all work.
    allowed_emails: str = ""

    # Maintenance mode blocks work routes while reads remain available.
    maintenance: bool = False

    new_planner: bool = False

    projects_enabled: bool = False

    subject_cores: bool = False

    subjects_enabled: bool = False

    @field_validator("database_url")
    @classmethod
    def use_async_driver(cls, value: str) -> str:
        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+asyncpg://" + value[len(prefix):]
        return value

    @model_validator(mode="after")
    def bypass_only_locally(self) -> "Settings":
        if self.allow_dev_bypass and self.app_env != "local":
            raise ValueError("ALLOW_DEV_BYPASS=true is only allowed with APP_ENV=local. Remove it (the default APP_ENV is 'production').")
        if self.allow_dev_bypass and not self.dev_user_id:
            raise ValueError("ALLOW_DEV_BYPASS=true needs DEV_USER_ID to be set (the user the bypass acts as).")
        return self

    @property
    def planning_deadline_seconds(self) -> int:
        return NEW_PLANNER_DEADLINE_SECONDS if self.new_planner else PLANNING_DEADLINE_SECONDS

    @property
    def sweeps_at_startup(self) -> bool:
        return self.app_env == "production" or self.sweep_interrupted_jobs

    @property
    def allowed_emails_set(self) -> frozenset[str]:
        return frozenset(e.strip().lower() for e in self.allowed_emails.split(",") if e.strip())

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


def new_planner_on() -> bool:
    """Read the planner switch. Off where the app's settings are absent, as in an offline tool."""
    try:
        return get_settings().new_planner
    except ValidationError:
        return False
