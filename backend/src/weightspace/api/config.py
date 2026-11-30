"""runtime configuration for the weightspace HTTP server."""

from __future__ import annotations

import dataclasses
import os
import pathlib

from weightspace.db import connection

DEFAULT_APP_BASE_URL = "http://localhost:8000"
DEFAULT_SESSION_TTL_DAYS = 14
DEFAULT_SUBMIT_GRACE_SECONDS = 1
DEFAULT_API_RATE_LIMIT_PER_MIN = 120
DEFAULT_WRITE_RATE_LIMIT_PER_MIN = 30
# repo layout: backend/src/weightspace/api/config.py -> frontend/dist/
DEFAULT_FRONTEND_DIST_DIR: pathlib.Path = (
    pathlib.Path(__file__).resolve().parents[4] / "frontend" / "dist"
)


def _parse_bool(raw: str | None, *, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes"}:
        return True
    if lowered in {"0", "false", "no"}:
        return False
    raise ValueError(
        f"Boolean env var must be true/false/1/0, got {raw!r}."
    )


def _parse_positive_int(
    raw: str | None, *, default: int, name: str
) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        parsed = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}.") from exc
    if parsed <= 0:
        raise ValueError(f"{name} must be positive, got {parsed}.")
    return parsed


def _parse_nonnegative_int(
    raw: str | None, *, default: int, name: str
) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        parsed = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}.") from exc
    if parsed < 0:
        raise ValueError(f"{name} must be non-negative, got {parsed}.")
    return parsed


@dataclasses.dataclass(frozen=True)
class Settings:
    """validated server settings loaded from environment variables.

    Attributes:
        database_url: postgres connection string.
        github_client_id: github oauth app client id (empty if unconfigured).
        github_client_secret: github oauth app secret (empty if unconfigured).
        app_base_url: external origin used to build oauth callback URLs.
        session_cookie_secure: whether session cookies set the Secure flag.
        session_ttl_days: session lifetime in days.
        submit_grace_seconds: post-expiry latency grace window in seconds.
        metrics_token: optional bearer token gating GET /api/metrics.
        api_rate_limit_per_min: per-IP request cap per minute on /api/*.
        write_rate_limit_per_min: per-user start/submit cap per minute.
        frontend_dist_dir: optional path to built frontend/dist static assets.
    """

    database_url: str
    github_client_id: str = ""
    github_client_secret: str = ""
    app_base_url: str = DEFAULT_APP_BASE_URL
    session_cookie_secure: bool = False
    session_ttl_days: int = DEFAULT_SESSION_TTL_DAYS
    submit_grace_seconds: int = DEFAULT_SUBMIT_GRACE_SECONDS
    metrics_token: str = ""
    api_rate_limit_per_min: int = DEFAULT_API_RATE_LIMIT_PER_MIN
    write_rate_limit_per_min: int = DEFAULT_WRITE_RATE_LIMIT_PER_MIN
    frontend_dist_dir: pathlib.Path | None = DEFAULT_FRONTEND_DIST_DIR

    @property
    def github_callback_url(self) -> str:
        """full oauth callback URL registered with github."""
        return f"{self.app_base_url.rstrip('/')}/api/auth/github/callback"

    @property
    def github_oauth_configured(self) -> bool:
        """whether both github oauth client id and secret are present."""
        return bool(self.github_client_id and self.github_client_secret)

    @classmethod
    def from_env(cls) -> Settings:
        """loads and validates Settings from process environment variables.

        Returns:
            a populated Settings instance.
        """
        database_url = connection.get_database_url("DATABASE_URL")
        app_base_url = (
            os.environ.get("APP_BASE_URL", DEFAULT_APP_BASE_URL).strip()
            or DEFAULT_APP_BASE_URL
        )
        default_secure = app_base_url.startswith("https://")
        return cls(
            database_url=database_url,
            github_client_id=os.environ.get("GITHUB_CLIENT_ID", "").strip(),
            github_client_secret=os.environ.get(
                "GITHUB_CLIENT_SECRET", ""
            ).strip(),
            app_base_url=app_base_url,
            session_cookie_secure=_parse_bool(
                os.environ.get("SESSION_COOKIE_SECURE"),
                default=default_secure,
            ),
            session_ttl_days=_parse_positive_int(
                os.environ.get("SESSION_TTL_DAYS"),
                default=DEFAULT_SESSION_TTL_DAYS,
                name="SESSION_TTL_DAYS",
            ),
            submit_grace_seconds=_parse_nonnegative_int(
                os.environ.get("SUBMIT_GRACE_SECONDS"),
                default=DEFAULT_SUBMIT_GRACE_SECONDS,
                name="SUBMIT_GRACE_SECONDS",
            ),
            metrics_token=os.environ.get("METRICS_TOKEN", "").strip(),
            api_rate_limit_per_min=_parse_positive_int(
                os.environ.get("API_RATE_LIMIT_PER_MIN"),
                default=DEFAULT_API_RATE_LIMIT_PER_MIN,
                name="API_RATE_LIMIT_PER_MIN",
            ),
            write_rate_limit_per_min=_parse_positive_int(
                os.environ.get("WRITE_RATE_LIMIT_PER_MIN"),
                default=DEFAULT_WRITE_RATE_LIMIT_PER_MIN,
                name="WRITE_RATE_LIMIT_PER_MIN",
            ),
            frontend_dist_dir=pathlib.Path(
                os.environ.get(
                    "FRONTEND_DIST_DIR", str(DEFAULT_FRONTEND_DIST_DIR)
                )
            ),
        )
