"""local-staging demo tools for weightspace (never shipped to production).

this package lives outside ``backend/src`` so the wheel and the production
image never carry it. the staging image puts it on ``PYTHONPATH``.

modules:
- ``guard``: startup locality guard and strict ``DEMO_MODE`` parser; also
  ``python -m weightspace_demo.guard`` (run before migrations).
- ``router``: the ``/api/demo`` router (Host check, CSRF rules, seeding).
- ``app``: ``get_app`` uvicorn factory (guard, then ``create_app``).

demo API (served only with ``DEMO_MODE`` on; 404 otherwise). every route
requires a ``Host`` of ``localhost`` or ``127.0.0.1`` (port ignored, else
403). every POST requires ``Content-Type: application/json`` (else 415) and
``X-Demo-Request: 1`` (else 403). bodies reject extra fields and
out-of-range values with 422.

- ``GET /api/demo/status`` -> ``{"enabled": true}``
- ``POST /api/demo/users`` body ``{"count": 1..50}`` ->
  ``{"created": int, "users": [{"user_id": int, "display_name": str}]}``
- ``POST /api/demo/scores`` body ``{"runs": 1..500}`` ->
  ``{"created": int, "solved": int}`` (``solved`` counts the created runs
  with every row correct); 409 ``{"detail": str}`` if no demo users exist.
- ``POST /api/demo/reset`` body ``{}`` -> ``{"deleted": int}`` (demo users
  removed; their sessions, runs and best runs go by cascade).
"""
