"""RFC-009: `GET/PATCH /api/v1/reminders/settings` contra Postgres real.
Cubre: default `TRUE` para negocios nuevos (migración 0002), PATCH parcial
persiste, y ownership (scopeado por `business_id` de la sesión, nunca de
un parámetro)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from application.auth_service import SESSION_COOKIE_NAME
from tests.integration.conftest import build_admin_app, seed_business_with_admin

pytestmark = pytest.mark.integration

_PASSWORD = "contraseña-super-segura-123"


async def _login_cookies(client: TestClient, email: str, password: str = _PASSWORD) -> dict:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {SESSION_COOKIE_NAME: response.cookies[SESSION_COOKIE_NAME]}


async def test_defaults_to_both_enabled_for_a_new_business(
    session_factory: async_sessionmaker,
) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        response = client.get("/api/v1/reminders/settings", cookies=cookies)

    assert response.status_code == 200
    assert response.json() == {
        "reminders_24h_enabled": True,
        "reminders_2h_enabled": True,
    }


async def test_patch_persists_partial_update(session_factory: async_sessionmaker) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        patched = client.patch(
            "/api/v1/reminders/settings",
            json={"reminders_2h_enabled": False},
            cookies=cookies,
        )
        reread = client.get("/api/v1/reminders/settings", cookies=cookies)

    assert patched.status_code == 200
    body = patched.json()
    assert body["reminders_2h_enabled"] is False
    assert body["reminders_24h_enabled"] is True  # no tocado por el PATCH parcial

    assert reread.json() == body  # persistió de verdad, no solo en memoria


async def test_settings_are_scoped_per_business(session_factory: async_sessionmaker) -> None:
    _biz_a, _admin_a, email_a = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    _biz_b, _admin_b, email_b = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies_a = await _login_cookies(client, email_a)
        client.patch(
            "/api/v1/reminders/settings",
            json={"reminders_24h_enabled": False, "reminders_2h_enabled": False},
            cookies=cookies_a,
        )

        cookies_b = await _login_cookies(client, email_b)
        settings_b = client.get("/api/v1/reminders/settings", cookies=cookies_b)

    # El cambio de A no debe afectar a B.
    assert settings_b.json() == {
        "reminders_24h_enabled": True,
        "reminders_2h_enabled": True,
    }


async def test_rejects_without_session(session_factory: async_sessionmaker) -> None:
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        response = client.get("/api/v1/reminders/settings")

    assert response.status_code == 401
