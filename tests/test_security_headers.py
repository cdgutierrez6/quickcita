"""Hardening: `middleware/security_headers.py`. Cubre:

- los 3 headers estáticos (nosniff/DENY/referrer-policy) aparecen en una
  respuesta real (`TestClient` contra la app completa, `GET /health`);
- HSTS está AUSENTE en desarrollo (environment="development", el default
  real de `settings.environment` — ver `app/config.py`), para no romper
  `http://localhost` sin TLS;
- HSTS está PRESENTE cuando `include_hsts=True` (simulando producción),
  probado directo sobre el middleware (no sobre la app completa — la app
  real de este proceso de test queda fija en environment="development" por
  `tests/conftest.py`, así que esta rama se prueba aislada).
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.main as app_main
from middleware.security_headers import SecurityHeadersMiddleware


def test_static_security_headers_appear_on_a_real_response() -> None:
    with TestClient(app_main.app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_hsts_is_absent_in_development_so_local_http_still_works() -> None:
    with TestClient(app_main.app) as client:
        response = client.get("/health")

    assert "strict-transport-security" not in response.headers


def _build_test_app(*, include_hsts: bool) -> FastAPI:
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware, include_hsts=include_hsts)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"status": "ok"}

    return app


def test_hsts_is_present_when_include_hsts_is_true() -> None:
    app = _build_test_app(include_hsts=True)
    with TestClient(app) as client:
        response = client.get("/ping")

    assert response.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"
    # Los 3 estáticos siguen presentes en CUALQUIER entorno.
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_hsts_is_absent_when_include_hsts_is_false() -> None:
    app = _build_test_app(include_hsts=False)
    with TestClient(app) as client:
        response = client.get("/ping")

    assert "strict-transport-security" not in response.headers
