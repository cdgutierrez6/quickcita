"""RFC-009: `POST /api/v1/auth/login|logout`, `GET /api/v1/auth/me` contra
Postgres real. Cubre los invariantes de seguridad reales del contrato:

- la cookie es httpOnly+Secure+SameSite=Lax, y lo que queda en
  `admin_sessions.token_hash` es el HASH, nunca el token crudo;
- 401 genérico tanto para email inexistente como para password incorrecto
  (nunca se distingue el caso);
- el rate limiter bloquea tras varios intentos fallidos (429);
- logout borra la fila de `admin_sessions` (no solo la cookie del cliente);
- `/me` resuelve el `business_id` desde la cookie, nunca de un parámetro.

Nota de TestClient: httpx SÍ filtra cookies `Secure` cuando el `base_url`
es `http://` (confirmado empíricamente en esta sesión) — por eso estos
tests extraen el token del `Set-Cookie` de la respuesta de login
(`response.cookies[...]`) y lo pasan EXPLÍCITO como `cookies={...}` en cada
request posterior, en vez de confiar en que el jar del TestClient lo
reenvíe solo. En producción (HTTPS real) el navegador sí lo reenvía solo —
esto es puramente una limitación del transporte de test, no del código.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from application import auth_service
from infrastructure.db.models import AdminSession
from tests.integration.conftest import build_admin_app, seed_business_with_admin

pytestmark = pytest.mark.integration

_PASSWORD = "contraseña-super-segura-123"


def _login(client: TestClient, email: str, password: str):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


async def test_login_sets_httponly_secure_lax_cookie_and_stores_only_hash(
    session_factory: async_sessionmaker,
) -> None:
    business_id, admin_user_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        response = _login(client, email, _PASSWORD)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["business_id"] == str(business_id)

    set_cookie_header = response.headers.get("set-cookie", "")
    assert "HttpOnly" in set_cookie_header
    assert "Secure" in set_cookie_header
    assert "samesite=lax" in set_cookie_header.lower()

    raw_token = response.cookies.get(auth_service.SESSION_COOKIE_NAME)
    assert raw_token

    async with session_factory() as session:
        result = await session.execute(
            select(AdminSession).where(AdminSession.admin_user_id == admin_user_id)
        )
        stored = result.scalar_one()
        # El token crudo NUNCA se persiste — solo su hash sha256.
        assert stored.token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
        assert stored.token_hash != raw_token


async def test_wrong_password_returns_generic_401(session_factory: async_sessionmaker) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        response = _login(client, email, "contraseña-incorrecta-999")

    assert response.status_code == 401
    assert response.json()["detail"] == "invalid_credentials"


async def test_unknown_email_returns_the_same_generic_401(
    session_factory: async_sessionmaker,
) -> None:
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        response = _login(client, f"no-existe-{uuid.uuid4()}@example.com", "cualquier-cosa-123")

    assert response.status_code == 401
    assert response.json()["detail"] == "invalid_credentials"


async def test_login_blocks_after_too_many_failed_attempts(
    session_factory: async_sessionmaker,
) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        last_response = None
        for _ in range(6):  # max_attempts=5 en el limiter default
            last_response = _login(client, email, "contraseña-incorrecta-999")

    assert last_response.status_code == 429
    assert last_response.json()["detail"] == "too_many_attempts"


async def test_me_without_cookie_returns_401(session_factory: async_sessionmaker) -> None:
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        response = client.get("/api/v1/auth/me")

    assert response.status_code == 401


async def test_me_with_valid_session_returns_business_and_owner_email(
    session_factory: async_sessionmaker,
) -> None:
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD, role="owner"
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        login_response = _login(client, email, _PASSWORD)
        token = login_response.cookies[auth_service.SESSION_COOKIE_NAME]

        me_response = client.get(
            "/api/v1/auth/me", cookies={auth_service.SESSION_COOKIE_NAME: token}
        )

    assert me_response.status_code == 200
    body = me_response.json()
    assert body["business_id"] == str(business_id)
    assert body["owner_contact_email"] == email


async def test_logout_deletes_the_session_row_not_just_the_cookie(
    session_factory: async_sessionmaker,
) -> None:
    _business_id, admin_user_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        login_response = _login(client, email, _PASSWORD)
        token = login_response.cookies[auth_service.SESSION_COOKIE_NAME]

        logout_response = client.post(
            "/api/v1/auth/logout", cookies={auth_service.SESSION_COOKIE_NAME: token}
        )
        assert logout_response.status_code == 204

        me_response = client.get(
            "/api/v1/auth/me", cookies={auth_service.SESSION_COOKIE_NAME: token}
        )

    assert me_response.status_code == 401

    async with session_factory() as session:
        result = await session.execute(
            select(AdminSession).where(AdminSession.admin_user_id == admin_user_id)
        )
        assert result.scalar_one_or_none() is None


async def test_me_with_garbage_cookie_returns_401(session_factory: async_sessionmaker) -> None:
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        response = client.get(
            "/api/v1/auth/me", cookies={auth_service.SESSION_COOKIE_NAME: "token-inventado"}
        )

    assert response.status_code == 401


async def test_me_with_expired_session_returns_401(
    session_factory: async_sessionmaker,
) -> None:
    """Hallazgo del juez: la expiración real de sesión (`admin_sessions.
    expires_at` ya vencido) nunca se probó insertando la fila directamente
    — los tests existentes solo cubrían "sin cookie" y "cookie inventada"
    (que nunca tiene fila en `admin_sessions`), no el camino real de
    `resolve_business_id` donde SÍ existe la fila pero
    `expires_at <= now()` (ver el `WHERE ... AND expires_at > now()` de
    ese query). Inserta la fila YA vencida directamente (sin esperar 7
    días de TTL real) y confirma que se trata igual que una sesión
    inexistente: 401 genérico, nunca se distingue el caso."""
    _business_id, admin_user_id, _email = await seed_business_with_admin(session_factory)
    app = build_admin_app(session_factory)

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    async with session_factory() as session:
        session.add(
            AdminSession(
                admin_user_id=admin_user_id,
                token_hash=token_hash,
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            )
        )
        await session.commit()

    with TestClient(app) as client:
        response = client.get(
            "/api/v1/auth/me", cookies={auth_service.SESSION_COOKIE_NAME: raw_token}
        )

    assert response.status_code == 401
