"""github oauth handshake and session token helpers for weightspace."""

from __future__ import annotations

import dataclasses
import secrets
from urllib import parse as urllib_parse

import httpx2

from weightspace.api import config

SESSION_COOKIE_NAME = "ws_session"
OAUTH_STATE_COOKIE_NAME = "ws_oauth_state"
OAUTH_STATE_TTL_SECONDS = 600

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_OAUTH_EXCHANGE_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
MAX_DISPLAY_NAME_LENGTH = 64


class OAuthError(RuntimeError):
    """failure during the github oauth token or profile exchange."""


@dataclasses.dataclass(frozen=True)
class GitHubUser:
    """minimal identity retrieved from github's /user endpoint."""

    github_id: int
    display_name: str


def generate_token() -> str:
    """generates a cryptographically random URL-safe token.

    Returns:
        32-byte random base64url string.
    """
    return secrets.token_urlsafe(32)


def verify_oauth_state(
    expected_state: str | None, returned_state: str | None
) -> bool:
    """compares the stored oauth state cookie against the callback query param.

    Args:
        expected_state: state token read from the browser's cookie.
        returned_state: state token returned by github in the callback URL.

    Returns:
        True iff both are non-empty and match in constant time.
    """
    if not expected_state or not returned_state:
        return False
    return secrets.compare_digest(expected_state, returned_state)


def build_github_authorize_url(settings: config.Settings, state: str) -> str:
    """builds the github oauth authorization redirect URL.

    Args:
        settings: active server settings containing client id and callback URL.
        state: random CSRF state token also stored in the browser cookie.

    Returns:
        full github authorize URL with query parameters.
    """
    query = urllib_parse.urlencode(
        {
            "client_id": settings.github_client_id,
            "redirect_uri": settings.github_callback_url,
            "state": state,
        }
    )
    return f"{GITHUB_AUTHORIZE_URL}?{query}"


def exchange_github_code(
    settings: config.Settings,
    code: str,
    http_client: httpx2.Client,
) -> GitHubUser:
    """exchanges an oauth authorization code for the user's github identity.

    github's access token is used only to fetch /user and is immediately
    discarded rather than persisted.

    Args:
        settings: active server settings with github oauth credentials.
        code: temporary authorization code from github's callback.
        http_client: httpx2.Client for outbound requests (mockable in tests).

    Returns:
        GitHubUser containing stable numeric github_id and display_name.

    Raises:
        OAuthError: if github rejects the code or returns a malformed payload.
    """
    try:
        token_resp = http_client.post(
            GITHUB_OAUTH_EXCHANGE_URL,
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": settings.github_callback_url,
            },
            headers={"Accept": "application/json"},
            timeout=10.0,
        )
        token_resp.raise_for_status()
        token_data = token_resp.json()
    except (httpx2.HTTPError, ValueError) as exc:
        raise OAuthError(
            f"GitHub token exchange failed: {exc}"
        ) from exc

    access_token = token_data.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        error_code = token_data.get("error", "missing_access_token")
        raise OAuthError(
            f"GitHub token exchange returned no access_token ({error_code})."
        )

    try:
        user_resp = http_client.get(
            GITHUB_USER_URL,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
            },
            timeout=10.0,
        )
        user_resp.raise_for_status()
        user_data = user_resp.json()
    except (httpx2.HTTPError, ValueError) as exc:
        raise OAuthError(f"GitHub /user fetch failed: {exc}") from exc

    github_id = user_data.get("id")
    login = user_data.get("login")
    if isinstance(github_id, bool) or not isinstance(github_id, int):
        raise OAuthError(
            f"GitHub /user response missing integer id, got {github_id!r}."
        )
    if not isinstance(login, str) or not login.strip():
        raise OAuthError(
            f"GitHub /user response missing login string, got {login!r}."
        )

    return GitHubUser(
        github_id=github_id,
        display_name=login.strip()[:MAX_DISPLAY_NAME_LENGTH],
    )
