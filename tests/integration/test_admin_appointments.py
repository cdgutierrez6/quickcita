"""RFC-009: `GET /api/v1/appointments` contra Postgres real. Cubre
paginación por cursor (sin duplicados, sin saltos, orden estable) y
ownership (nunca se ve una cita de otro negocio, aunque se pida con
`cursor`/`status`/rango de fechas)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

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


async def _seed_appointments(
    conn: "asyncpg.Connection",  # noqa: F821
    business_id: uuid.UUID,
    *,
    count: int,
    status: str = "confirmed",
    start: datetime | None = None,
) -> list[uuid.UUID]:
    staff_id = await conn.fetchval(
        "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
        business_id,
    )
    service_id = await conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes) "
        "VALUES ($1, 'Servicio', 30) RETURNING id",
        business_id,
    )
    customer_id = await conn.fetchval(
        "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
        business_id,
        f"+57300{uuid.uuid4().int % 10_000_000:07d}",
    )
    base = start or (datetime.now(timezone.utc) + timedelta(days=1))
    ids = []
    for i in range(count):
        starts_at = base + timedelta(hours=i)
        appointment_id = await conn.fetchval(
            "INSERT INTO appointments "
            "(business_id, staff_id, customer_id, service_id, starts_at, ends_at, status) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id",
            business_id,
            staff_id,
            customer_id,
            service_id,
            starts_at,
            starts_at + timedelta(minutes=30),
            status,
        )
        ids.append(appointment_id)
    return ids


async def test_pagination_covers_all_rows_without_duplicates(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    expected_ids = await _seed_appointments(db_conn, business_id, count=7)
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)

        seen_ids: list[str] = []
        cursor = None
        for _ in range(10):  # tope defensivo contra un bug de loop infinito
            params = {"limit": 3}
            if cursor:
                params["cursor"] = cursor
            page = client.get("/api/v1/appointments", params=params, cookies=cookies)
            assert page.status_code == 200, page.text
            body = page.json()
            seen_ids.extend(item["id"] for item in body["items"])
            cursor = body["next_cursor"]
            if cursor is None:
                break

    assert len(seen_ids) == len(expected_ids) == 7
    assert len(set(seen_ids)) == 7  # sin duplicados entre páginas
    assert {uuid.UUID(i) for i in seen_ids} == set(expected_ids)


async def test_never_sees_another_business_appointments(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    business_a, _admin_a, email_a = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    business_b, _admin_b, _email_b = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    await _seed_appointments(db_conn, business_a, count=2)
    await _seed_appointments(db_conn, business_b, count=5)
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies_a = await _login_cookies(client, email_a)
        response = client.get(
            "/api/v1/appointments", params={"limit": 50}, cookies=cookies_a
        )

    assert response.status_code == 200
    assert len(response.json()["items"]) == 2  # nunca las 5 de business_b


async def test_filters_by_status(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    await _seed_appointments(db_conn, business_id, count=2, status="confirmed")
    await _seed_appointments(db_conn, business_id, count=3, status="cancelled")
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        response = client.get(
            "/api/v1/appointments",
            params={"status": "cancelled", "limit": 50},
            cookies=cookies,
        )

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 3
    assert all(item["status"] == "cancelled" for item in items)


async def test_rejects_invalid_status_filter(session_factory: async_sessionmaker) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        response = client.get(
            "/api/v1/appointments", params={"status": "no_es_un_status"}, cookies=cookies
        )

    assert response.status_code == 422


async def test_rejects_malformed_cursor(session_factory: async_sessionmaker) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        response = client.get(
            "/api/v1/appointments", params={"cursor": "no-es-base64-valido!!"}, cookies=cookies
        )

    assert response.status_code == 400
