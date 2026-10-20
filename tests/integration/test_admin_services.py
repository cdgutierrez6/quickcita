"""RFC-009: `interfaces/http/admin/services_router.py` contra Postgres
real. Cubre los invariantes frágiles del contrato de `services`:

- ownership real (404 único, sin distinguir "no existe" de "no es tuyo");
- soft-delete SIEMPRE (`DELETE` nunca borra la fila, solo `is_active=false`);
- el 409 de "único servicio activo con citas pending_provider/confirmed
  que lo referencian" — y que NO dispara si hay OTRO servicio activo
  disponible, o si las citas que lo referencian ya no están
  pending_provider/confirmed.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from application import services_catalog_service as catalog
from application.auth_service import SESSION_COOKIE_NAME
from domain.errors import ServiceHasActiveAppointmentsError
from infrastructure.db.models import Service
from tests.integration.conftest import build_admin_app, seed_business_with_admin

pytestmark = pytest.mark.integration

_PASSWORD = "contraseña-super-segura-123"


async def _login_cookies(client: TestClient, email: str, password: str = _PASSWORD) -> dict:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {SESSION_COOKIE_NAME: response.cookies[SESSION_COOKIE_NAME]}


async def _insert_appointment(
    conn: "asyncpg.Connection",  # noqa: F821
    *,
    business_id: uuid.UUID,
    staff_id: uuid.UUID,
    customer_id: uuid.UUID,
    service_id: uuid.UUID,
    status: str,
    starts_at: datetime,
) -> uuid.UUID:
    return await conn.fetchval(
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


async def test_create_and_list_services(session_factory: async_sessionmaker) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        create = client.post(
            "/api/v1/services",
            json={"name": "Corte de cabello", "duration_minutes": 30, "price_cents": 2000000},
            cookies=cookies,
        )
        assert create.status_code == 201, create.text

        listing = client.get("/api/v1/services", cookies=cookies)

    assert listing.status_code == 200
    names = [s["name"] for s in listing.json()]
    assert "Corte de cabello" in names


async def test_list_excludes_inactive_unless_include_inactive(
    session_factory: async_sessionmaker,
) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        created = client.post(
            "/api/v1/services",
            json={"name": "Manicure", "duration_minutes": 45},
            cookies=cookies,
        ).json()
        service_id = created["id"]

        deactivated = client.patch(
            f"/api/v1/services/{service_id}", json={"is_active": False}, cookies=cookies
        )
        assert deactivated.status_code == 200

        default_listing = client.get("/api/v1/services", cookies=cookies).json()
        full_listing = client.get(
            "/api/v1/services?include_inactive=true", cookies=cookies
        ).json()

    assert service_id not in [s["id"] for s in default_listing]
    assert service_id in [s["id"] for s in full_listing]


async def test_cannot_update_or_delete_another_business_service(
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
        service = client.post(
            "/api/v1/services",
            json={"name": "Servicio de A", "duration_minutes": 20},
            cookies=cookies_a,
        ).json()

        cookies_b = await _login_cookies(client, email_b)
        update_attempt = client.patch(
            f"/api/v1/services/{service['id']}",
            json={"name": "secuestrado por B"},
            cookies=cookies_b,
        )
        delete_attempt = client.delete(
            f"/api/v1/services/{service['id']}", cookies=cookies_b
        )

    assert update_attempt.status_code == 404
    assert delete_attempt.status_code == 404


async def test_delete_is_soft_never_removes_the_row(
    session_factory: async_sessionmaker,
) -> None:
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        service = client.post(
            "/api/v1/services",
            json={"name": "Barba", "duration_minutes": 15},
            cookies=cookies,
        ).json()

        delete_response = client.delete(
            f"/api/v1/services/{service['id']}", cookies=cookies
        )

    assert delete_response.status_code == 204

    async with session_factory() as session:
        row = await session.get(Service, uuid.UUID(service["id"]))
        assert row is not None  # la fila sigue ahí.
        assert row.is_active is False


async def test_patch_with_explicit_null_price_cents_resets_it_to_zero(
    session_factory: async_sessionmaker,
) -> None:
    """Hallazgo del juez: `update_service` trataba "price_cents no vino en
    el payload" IGUAL que "vino explícitamente como null"
    (`if price_cents is not None`), así que un PATCH con
    `{"price_cents": null}` nunca limpiaba el precio. Fix: mismo patrón
    `*_set` que `cal_com_user_id_set` (ver `staff_router.py`), pero el
    "limpio" para ESTE campo es `0` (el servicio queda gratis/sin precio),
    no SQL NULL — `services.price_cents` es `NOT NULL DEFAULT 0`
    (ver `infrastructure/db/models.py`), igual sentinel que ya usa
    `create_service` cuando no mandan precio."""
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        service = client.post(
            "/api/v1/services",
            json={"name": "Corte premium", "duration_minutes": 30, "price_cents": 50000},
            cookies=cookies,
        ).json()
        assert service["price_cents"] == 50000

        response = client.patch(
            f"/api/v1/services/{service['id']}",
            json={"price_cents": None},
            cookies=cookies,
        )

    assert response.status_code == 200, response.text
    assert response.json()["price_cents"] == 0

    async with session_factory() as session:
        row = await session.get(Service, uuid.UUID(service["id"]))
        assert row.price_cents == 0


async def test_patch_without_price_cents_field_leaves_price_intact(
    session_factory: async_sessionmaker,
) -> None:
    """Caso contrario al de arriba, para no romperlo con el fix: un PATCH
    que NO incluye `price_cents` en el body (p. ej. solo renombra el
    servicio) debe dejar el precio existente intacto — `price_cents_set`
    debe ser `False` cuando el campo no vino, no cuando vino `null`."""
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        service = client.post(
            "/api/v1/services",
            json={"name": "Corte premium", "duration_minutes": 30, "price_cents": 50000},
            cookies=cookies,
        ).json()
        assert service["price_cents"] == 50000

        response = client.patch(
            f"/api/v1/services/{service['id']}",
            json={"name": "Corte premium (renombrado)"},
            cookies=cookies,
        )

    assert response.status_code == 200, response.text
    assert response.json()["price_cents"] == 50000
    assert response.json()["name"] == "Corte premium (renombrado)"

    async with session_factory() as session:
        row = await session.get(Service, uuid.UUID(service["id"]))
        assert row.price_cents == 50000


async def test_409_when_deactivating_the_only_active_service_with_live_appointments(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        service = client.post(
            "/api/v1/services",
            json={"name": "Único servicio", "duration_minutes": 30},
            cookies=cookies,
        ).json()

        staff_id = await db_conn.fetchval(
            "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
            business_id,
        )
        customer_id = await db_conn.fetchval(
            "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
            business_id,
            f"+57300{uuid.uuid4().int % 10_000_000:07d}",
        )
        await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=uuid.UUID(service["id"]),
            status="confirmed",
            starts_at=datetime.now(timezone.utc) + timedelta(days=1),
        )

        conflict = client.patch(
            f"/api/v1/services/{service['id']}", json={"is_active": False}, cookies=cookies
        )

    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "service_has_active_appointments"


async def test_no_409_when_another_active_service_still_exists(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        service_1 = client.post(
            "/api/v1/services",
            json={"name": "Servicio 1", "duration_minutes": 30},
            cookies=cookies,
        ).json()
        client.post(
            "/api/v1/services",
            json={"name": "Servicio 2", "duration_minutes": 30},
            cookies=cookies,
        )

        staff_id = await db_conn.fetchval(
            "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
            business_id,
        )
        customer_id = await db_conn.fetchval(
            "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
            business_id,
            f"+57300{uuid.uuid4().int % 10_000_000:07d}",
        )
        await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=uuid.UUID(service_1["id"]),
            status="confirmed",
            starts_at=datetime.now(timezone.utc) + timedelta(days=1),
        )

        # Hay un SEGUNDO servicio activo (service_2) -> no se cumple "es el
        # ÚNICO activo" -> debe permitirse desactivar service_1 aunque
        # tenga una cita confirmed.
        response = client.patch(
            f"/api/v1/services/{service_1['id']}", json={"is_active": False}, cookies=cookies
        )

    assert response.status_code == 200
    assert response.json()["is_active"] is False


async def test_no_409_when_appointments_are_already_cancelled(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        service = client.post(
            "/api/v1/services",
            json={"name": "Único servicio", "duration_minutes": 30},
            cookies=cookies,
        ).json()

        staff_id = await db_conn.fetchval(
            "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
            business_id,
        )
        customer_id = await db_conn.fetchval(
            "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
            business_id,
            f"+57300{uuid.uuid4().int % 10_000_000:07d}",
        )
        await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=uuid.UUID(service["id"]),
            status="cancelled",  # no cuenta para el 409
            starts_at=datetime.now(timezone.utc) + timedelta(days=1),
        )

        response = client.patch(
            f"/api/v1/services/{service['id']}", json={"is_active": False}, cookies=cookies
        )

    assert response.status_code == 200


async def test_409_on_delete_when_service_has_active_appointments(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    """Hallazgo del juez: la rama 409 de `_has_active_appointments` solo
    estaba probada vía `PATCH {"is_active": false}` — nunca vía
    `DELETE /api/v1/services/{id}`, aunque ambos caminos comparten la
    MISMA función (`soft_delete_service` llama a `update_service`, ver su
    docstring). Un bug que rompiera esa función y solo se detectara desde
    el lado PATCH habría dejado DELETE pasar un 204 indebido sin que
    ningún test lo notara."""
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        service = client.post(
            "/api/v1/services",
            json={"name": "Único servicio", "duration_minutes": 30},
            cookies=cookies,
        ).json()

        staff_id = await db_conn.fetchval(
            "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
            business_id,
        )
        customer_id = await db_conn.fetchval(
            "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
            business_id,
            f"+57300{uuid.uuid4().int % 10_000_000:07d}",
        )
        await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=uuid.UUID(service["id"]),
            status="pending_provider",
            starts_at=datetime.now(timezone.utc) + timedelta(days=1),
        )

        conflict = client.delete(f"/api/v1/services/{service['id']}", cookies=cookies)

    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "service_has_active_appointments"

    async with session_factory() as session:
        row = await session.get(Service, uuid.UUID(service["id"]))
        # El 409 se lanza ANTES de tocar la fila -> sigue activa.
        assert row.is_active is True


async def test_concurrent_deactivation_is_serialized_by_a_row_lock(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    """Hallazgo del juez (Mayor, TOCTOU real): sin lock, dos requests
    concurrentes desactivando servicios DISTINTOS del MISMO negocio (los
    dos activos, los dos con una cita `confirmed` viva) podían leer ambas
    "hay 2 servicios activos" al mismo tiempo, pasar el chequeo
    `active_count <= 1`, y terminar las dos con commit exitoso — dejando
    el negocio con CERO servicios activos aunque ambos tuvieran citas
    vivas referenciándolos. Con `_lock_and_count_active_services`
    (`FOR UPDATE` bloqueante, ver ese docstring) la segunda transacción
    debe esperar a que la primera termine y releer el conteo YA
    actualizado -> al menos una de las dos DEBE recibir el 409, sin
    importar cuál gane la carrera."""
    business_id, _admin_id, _email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )

    async with session_factory() as setup_session:
        service_a = await catalog.create_service(
            setup_session,
            business_id,
            name="Servicio A",
            duration_minutes=30,
            price_cents=None,
        )
        service_b = await catalog.create_service(
            setup_session,
            business_id,
            name="Servicio B",
            duration_minutes=30,
            price_cents=None,
        )

    staff_id = await db_conn.fetchval(
        "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
        business_id,
    )
    customer_id = await db_conn.fetchval(
        "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
        business_id,
        f"+57300{uuid.uuid4().int % 10_000_000:07d}",
    )
    # Horarios distintos para el MISMO staff: si coincidieran, el EXCLUDE
    # constraint de `appointments` (staff_id + time_range solapado, ver
    # infrastructure/db/models.py::Appointment) chocaría entre las dos
    # citas de setup -- eso sería un error de la fixture, no del código
    # bajo prueba.
    base_start = datetime.now(timezone.utc) + timedelta(days=1)
    for offset_hours, service_id in enumerate((service_a.id, service_b.id)):
        await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=service_id,
            status="confirmed",
            starts_at=base_start + timedelta(hours=offset_hours),
        )

    async def _deactivate(service_id: uuid.UUID) -> str:
        async with session_factory() as session:
            try:
                await catalog.update_service(session, business_id, service_id, is_active=False)
            except ServiceHasActiveAppointmentsError:
                return "conflict"
            return "ok"

    results = await asyncio.gather(_deactivate(service_a.id), _deactivate(service_b.id))

    assert "conflict" in results, (
        "al menos una de las dos desactivaciones concurrentes debe chocar con el "
        "409 -- si ambas devuelven 'ok' el negocio quedó sin NINGÚN servicio activo "
        "con citas vivas (exactamente el TOCTOU que este test cierra)."
    )
