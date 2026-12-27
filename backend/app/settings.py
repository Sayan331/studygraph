"""
settings.py - reads the backend's configuration from the environment / .env file.

Why this file exists:
- Every setting the app needs is declared once, with its type.
- Required values that are missing stop the app at startup with a clear error.
- The database URL is converted to use the async driver (asyncpg).
Other files never read .env directly; they call get_settings().
"""
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PLANNING_DEADLINE_SECONDS = 900               # 15 min for a whole planning job
NEW_PLANNER_DEADLINE_SECONDS = 1800           # 30 min: the longer planning makes more calls


class Settings(BaseSettings):
    # Where to read values from. Names match case-insensitively,
    # so DATABASE_URL in .env fills database_url here.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # unknown lines in .env are ignored, not errors
        hide_input_in_errors=True,  # a startup error must never echo the settings (they hold the database URL and keys)
    )

    # Required: min_length=1 means an empty value counts as missing.
    database_url: str = Field(min_length=1)
    supabase_url: str = Field(min_length=1)            # also where the login tokens' public keys (JWKS) and the expected issuer come from
    supabase_secret_key: str = ""                      # optional: nothing in the backend uses it (the DB is reached directly); do not deploy it

    # Optional for now: only needed for YouTube ingestion and later.
    youtube_api_key: str = ""
    supadata_api_key: str = ""
    tavily_api_key: str = ""      # web search (provider chosen in config/limits.yaml); empty = not configured
    serper_api_key: str = ""

    # Where the server runs. DEFAULTS TO "production" so that forgetting this variable is the safe mistake; your own PC's backend/.env says "local".
    app_env: Literal["local", "production"] = "production"

    # Local-only shortcut: with ALLOW_DEV_BYPASS=true a request WITHOUT a login token acts as DEV_USER_ID, so the old scripts
    # keep working. It cannot be switched on outside APP_ENV=local: the server refuses to start (see `bypass_only_locally`).
    dev_user_id: str = ""
    allow_dev_bypass: bool = False

    # At startup the API marks jobs still 'queued'/'running' as 'needs_key' (the process that ran them is gone). Only the deployed server does that
    # by itself: a developer's PC uses the same database, so a local start would interrupt a learner's live job. SWEEP_INTERRUPTED_JOBS=true switches
    # it on elsewhere (to test kill-and-resume; without it a killed local job counts as running for up to `stuck_after_minutes`).
    sweep_interrupted_jobs: bool = False

    allowed_origins: str = "http://localhost:3000"

    # Invite-only launch: only these emails may start work or spend quota; everyone else may read the public sample.
    # Comma-separated, compared case-insensitively. EMPTY MEANS NOBODY (the safe mistake). Lives in the server's environment only, never in the repo.
    allowed_emails: str = ""

    # Kill switch: MAINTENANCE=true makes every route that starts work answer 503 while reading keeps working. Restart the API after changing it.
    maintenance: bool = False

    # The longer planner, built step by step. OFF = planning behaves as before. ON = a 30-minute job limit, each module's details are saved as soon as
    # they are written, and a module that is waiting to retry lets another one use its place.
    new_planner: bool = False

    # Projects (interview questions about your own repository or description). OFF = no menu entry, and every /projects route answers "not switched
    # on yet". My data and deleting do not depend on it. Restart the API after changing it.
    projects_enabled: bool = False

    # Subject cores (prepared subjects copied into a roadmap with no model call). OFF = nothing can be copied. Making, publishing and
    # withdrawing a core is done by scripts/subject_core.py on the owner's PC and does not depend on this. Restart the API after changing it.
    subject_cores: bool = False

    # The subject form (M10 step 3): a goal and a job description become a list of subjects to choose from. OFF = "New roadmap" is the form
    # it was, and every /subjects route answers "not switched on yet". Restart the API after changing it.
    subjects_enabled: bool = False

    @field_validator("database_url")
    @classmethod
    def use_async_driver(cls, value: str) -> str:
        """Supabase gives postgresql://...; SQLAlchemy's async mode needs postgresql+asyncpg://..."""
        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+asyncpg://" + value[len(prefix):]
        return value

    @model_validator(mode="after")
    def bypass_only_locally(self) -> "Settings":
        """The dev bypass is a hole by design; it may exist only on a developer's machine. Refuse to start otherwise."""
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
        """'A@x.com, b@y.com ,' -> {'a@x.com', 'b@y.com'}: trimmed, lower-cased, blanks dropped."""
        return frozenset(e.strip().lower() for e in self.allowed_emails.split(",") if e.strip())

    @property
    def allowed_origins_list(self) -> list[str]:
        """'a.com, b.com' -> ['a.com', 'b.com'] for the CORS middleware."""
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    """Build Settings once and reuse it (reading .env on every call would be wasteful)."""
    return Settings()