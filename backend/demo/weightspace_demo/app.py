"""uvicorn factory for the staging image: guard first, then the app.

``uvicorn weightspace_demo.app:get_app --factory``. with demo mode off the
staging image serves exactly the production app; with it on, the demo router
is added ahead of the static frontend mount.
"""

from __future__ import annotations

import fastapi

from weightspace.api import app as api_app
from weightspace.api import config
from weightspace_demo import guard, router


def get_app() -> fastapi.FastAPI:
    """runs the startup guard, then builds the app.

    Returns:
        ``create_app(extra_routers=[demo router])`` with demo mode on, else
        plain ``create_app()``.

    Raises:
        guard.GuardError: if any startup rule is broken.
    """
    result = guard.run_guard()
    if not result.demo_mode:
        return api_app.create_app()
    settings = config.Settings.from_env()
    # re-check the parsed settings the app will actually use.
    guard.check_app_config(
        settings.app_base_url, settings.session_cookie_secure
    )
    return api_app.create_app(
        settings=settings, extra_routers=[router.create_demo_router()]
    )
