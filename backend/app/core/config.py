from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SWP_", env_file=".env", extra="ignore")

    # Required: no default, so no database password lives in source. Set SWP_DATABASE_URL in every environment.
    database_url: str
    # Must be supplied via environment / secret store in every real deployment.
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    reporting_currency_default: str = "USD"
    cors_origins: list[str] = []
    max_request_bytes: int = 25 * 1024 * 1024  # same 25 MB as the nginx client_max_body_size
    hide_chief_roles: bool = True  # leave "Chief ..." roles out of lists and reports for now (SWP_HIDE_CHIEF_ROLES=false shows them)
    enable_docs: bool = False  # API docs only on request (SWP_ENABLE_DOCS=true), never by default

    def require_secret(self) -> str:
        if len(self.jwt_secret) < MIN_SECRET_LENGTH:
            raise RuntimeError(f"SWP_JWT_SECRET must be set to a value of at least {MIN_SECRET_LENGTH} characters")
        return self.jwt_secret


# Markers used by this project's example files (.env.example: "change-me"); a value containing one was copied, not set.
PLACEHOLDER_MARKERS = ("changeme", "change-me", "change_me", "placeholder")


def _is_placeholder(value: str) -> bool:
    v = value.lower()
    return any(m in v for m in PLACEHOLDER_MARKERS)


def validate_database_url(url: str) -> None:
    """Checks shared by the API and migrations (which need the database, not the token secret)."""
    if not url.strip():
        raise RuntimeError("SWP_DATABASE_URL must not be empty")
    try:
        password = make_url(url).password or ""
    except ArgumentError:
        raise RuntimeError("SWP_DATABASE_URL is not a valid database URL") from None
    if _is_placeholder(str(password)):
        raise RuntimeError("SWP_DATABASE_URL still has the example placeholder password; set a real one")


def validate_settings(s: Settings) -> None:
    """Fail at startup, not on the first request, when the configuration cannot run safely."""
    if len(s.jwt_secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(f"SWP_JWT_SECRET must be set to a value of at least {MIN_SECRET_LENGTH} characters")
    if _is_placeholder(s.jwt_secret):
        raise RuntimeError("SWP_JWT_SECRET is still the example placeholder; generate one (openssl rand -hex 32)")
    validate_database_url(s.database_url)


@lru_cache
def get_settings() -> Settings:
    return Settings()
