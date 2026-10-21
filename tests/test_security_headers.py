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


def _build_app_with_an_unhandled_exception() -> FastAPI:
    app = FastAPI()

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("fallo no manejado, a propósito, para este test")

    return app


def test_headers_are_absent_on_a_real_500_with_the_old_add_middleware_pattern() -> None:
    """Regresión del hallazgo del security-auditor (hardening, MEDIO):
    `app.add_middleware(...)` registra el middleware COMO una capa de
    Starlette, pero `ServerErrorMiddleware` — el que Starlette agrega
    automáticamente para convertir cualquier excepción no manejada en un
    500 — se monta POR FUERA de TODAS las capas de `add_middleware`. Un
    500 real nunca pasa por `SecurityHeadersMiddleware` con este patrón,
    aunque sí lo haga cualquier respuesta normal (200/4xx) — verificado
    empíricamente aquí, no una suposición. Este test fija el patrón VIEJO
    a propósito (NO es el que usa `app.main.app` en producción, ver el
    siguiente test) para dejar constancia del bug que motivó el fix."""
    app = _build_app_with_an_unhandled_exception()
    app.add_middleware(SecurityHeadersMiddleware, include_hsts=False)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom")

    assert response.status_code == 500
    assert "x-content-type-options" not in response.headers


def test_headers_appear_on_a_real_500_when_middleware_wraps_the_app_from_outside() -> None:
    """El patrón correcto (el que usa `app/main.py` desde este fix, ver
    ese módulo): la app se envuelve POR FUERA, así que
    `SecurityHeadersMiddleware` queda FUERA de `ServerErrorMiddleware` —
    un 500 real, sin importar qué excepción lo causó, sí pasa por este
    middleware antes de llegar al cliente."""
    inner_app = _build_app_with_an_unhandled_exception()
    wrapped_app = SecurityHeadersMiddleware(inner_app, include_hsts=False)

    with TestClient(wrapped_app, raise_server_exceptions=False) as client:
        response = client.get("/boom")

    assert response.status_code == 500
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
