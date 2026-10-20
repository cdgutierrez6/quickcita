"""RFC-009: `interfaces/http/admin/staff_router.py` contra Postgres real.
Cubre ownership real (404 único) y el reemplazo de `staff_services`
(`PUT .../services`), incluido el caso donde alguno de los `service_ids`
pertenece a OTRO negocio (debe rechazarse por completo, sin tocar fila
alguna)."""

from __future__ import annotations

import uuid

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


async def test_create_list_and_update_staff(session_factory: async_sessionmaker) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        created = client.post(
            "/api/v1/staff",
            json={"full_name": "Dra. Ana", "cal_com_user_id": "cal-123"},
            cookies=cookies,
        )
        assert created.status_code == 201, created.text
        staff_id = created.json()["id"]

        listing = client.get("/api/v1/staff", cookies=cookies)
        assert any(s["id"] == staff_id for s in listing.json())

        updated = client.patch(
            f"/api/v1/staff/{staff_id}", json={"is_active": False}, cookies=cookies
        )

    assert updated.status_code == 200
    assert updated.json()["is_active"] is False
    assert updated.json()["cal_com_user_id"] == "cal-123"  # no tocado por el PATCH


async def test_patch_can_clear_cal_com_user_id_explicitly(
    session_factory: async_sessionmaker,
) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        created = client.post(
            "/api/v1/staff",
            json={"full_name": "Dr. Luis", "cal_com_user_id": "cal-999"},
            cookies=cookies,
        ).json()

        cleared = client.patch(
            f"/api/v1/staff/{created['id']}",
            json={"cal_com_user_id": None},
            cookies=cookies,
        )
        untouched = client.patch(
            f"/api/v1/staff/{created['id']}",
            json={"full_name": "Dr. Luis Fernando"},
            cookies=cookies,
        )

    assert cleared.status_code == 200
    assert cleared.json()["cal_com_user_id"] is None
    # El segundo PATCH no manda cal_com_user_id -> debe seguir en None, no
    # "revivir" ningún valor viejo.
    assert untouched.json()["cal_com_user_id"] is None
    assert untouched.json()["full_name"] == "Dr. Luis Fernando"


async def test_cannot_read_or_update_another_business_staff(
    session_factory: async_sessionmaker,
) -> None:
    _biz_a, _admin_a, email_a = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    _biz_b, _admin_b, email_b = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies_a = await _login_cookies(client, email_a)
        staff = client.post(
            "/api/v1/staff", json={"full_name": "Staff de A"}, cookies=cookies_a
        ).json()

        cookies_b = await _login_cookies(client, email_b)
        update_attempt = client.patch(
            f"/api/v1/staff/{staff['id']}", json={"is_active": False}, cookies=cookies_b
        )
        services_attempt = client.get(
            f"/api/v1/staff/{staff['id']}/services", cookies=cookies_b
        )

    assert update_attempt.status_code == 404
    assert services_attempt.status_code == 404


async def test_replace_staff_services_sets_the_full_set(
    session_factory: async_sessionmaker,
) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        staff = client.post(
            "/api/v1/staff", json={"full_name": "Peluquero"}, cookies=cookies
        ).json()
        service_1 = client.post(
            "/api/v1/services",
            json={"name": "Corte", "duration_minutes": 30},
            cookies=cookies,
        ).json()
        service_2 = client.post(
            "/api/v1/services",
            json={"name": "Tinte", "duration_minutes": 60},
            cookies=cookies,
        ).json()

        replaced = client.put(
            f"/api/v1/staff/{staff['id']}/services",
            json={"service_ids": [service_1["id"], service_2["id"]]},
            cookies=cookies,
        )
        assert replaced.status_code == 200
        assert {s["id"] for s in replaced.json()} == {service_1["id"], service_2["id"]}

        # Reemplazar de nuevo con solo uno -> el otro debe desaparecer de
        # la asociación (es un REEMPLAZO, no un append).
        narrowed = client.put(
            f"/api/v1/staff/{staff['id']}/services",
            json={"service_ids": [service_1["id"]]},
            cookies=cookies,
        )

    assert narrowed.status_code == 200
    assert [s["id"] for s in narrowed.json()] == [service_1["id"]]


async def test_replace_staff_services_rejects_service_from_another_business(
    session_factory: async_sessionmaker,
) -> None:
    _biz_a, _admin_a, email_a = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    _biz_b, _admin_b, email_b = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies_a = await _login_cookies(client, email_a)
        staff_a = client.post(
            "/api/v1/staff", json={"full_name": "Staff de A"}, cookies=cookies_a
        ).json()
        own_service = client.post(
            "/api/v1/services",
            json={"name": "Servicio de A", "duration_minutes": 30},
            cookies=cookies_a,
        ).json()

        cookies_b = await _login_cookies(client, email_b)
        foreign_service = client.post(
            "/api/v1/services",
            json={"name": "Servicio de B", "duration_minutes": 30},
            cookies=cookies_b,
        ).json()

        attempt = client.put(
            f"/api/v1/staff/{staff_a['id']}/services",
            json={"service_ids": [own_service["id"], foreign_service["id"]]},
            cookies=cookies_a,
        )

        # Todo o nada: ni siquiera own_service debe haber quedado asociado.
        after = client.get(
            f"/api/v1/staff/{staff_a['id']}/services", cookies=cookies_a
        )

    assert attempt.status_code == 404
    assert after.json() == []
