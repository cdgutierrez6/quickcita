"""RFC-009: `interfaces/http/admin/staff_router.py` contra Postgres real.
Cubre ownership real (404 único), el reemplazo de `staff_services`
(`PUT .../services`), incluido el caso donde alguno de los `service_ids`
pertenece a OTRO negocio (debe rechazarse por completo, sin tocar fila
alguna); y el 409 de "staff con citas pending_provider/confirmed vivas"
(hardening: cierra la asimetría con `test_admin_services.py`, que ya
cubría el 409 equivalente de Services)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from application import staff_service as staff_app
from application.auth_service import SESSION_COOKIE_NAME
from domain.errors import StaffHasActiveAppointmentsError
from infrastructure.db.models import Staff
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


async def test_409_when_deactivating_staff_with_a_live_appointment(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    """Hardening: `staff_service.py` no validaba citas activas antes de
    permitir `is_active=false`, a diferencia de
    `services_catalog_service.py` (ver `test_admin_services.py`). A
    diferencia de la regla de Services, esta NO exige que sea el único
    staff activo — cualquier staff con una cita `confirmed`/
    `pending_provider` viva se rechaza."""
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        staff = client.post(
            "/api/v1/staff", json={"full_name": "Dra. Ana"}, cookies=cookies
        ).json()
        service = client.post(
            "/api/v1/services",
            json={"name": "Corte", "duration_minutes": 30},
            cookies=cookies,
        ).json()

        customer_id = await db_conn.fetchval(
            "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
            business_id,
            f"+57300{uuid.uuid4().int % 10_000_000:07d}",
        )
        await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=uuid.UUID(staff["id"]),
            customer_id=customer_id,
            service_id=uuid.UUID(service["id"]),
            status="confirmed",
            starts_at=datetime.now(timezone.utc) + timedelta(days=1),
        )

        conflict = client.patch(
            f"/api/v1/staff/{staff['id']}", json={"is_active": False}, cookies=cookies
        )

    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "staff_has_active_appointments"

    async with session_factory() as session:
        row = await session.get(Staff, uuid.UUID(staff["id"]))
        # El 409 se lanza ANTES de tocar la fila -> sigue activo.
        assert row.is_active is True


async def test_no_409_when_deactivating_staff_with_only_cancelled_appointments(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        staff = client.post(
            "/api/v1/staff", json={"full_name": "Dr. Luis"}, cookies=cookies
        ).json()
        service = client.post(
            "/api/v1/services",
            json={"name": "Corte", "duration_minutes": 30},
            cookies=cookies,
        ).json()

        customer_id = await db_conn.fetchval(
            "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
            business_id,
            f"+57300{uuid.uuid4().int % 10_000_000:07d}",
        )
        await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=uuid.UUID(staff["id"]),
            customer_id=customer_id,
            service_id=uuid.UUID(service["id"]),
            status="cancelled",  # no cuenta para el 409
            starts_at=datetime.now(timezone.utc) + timedelta(days=1),
        )

        response = client.patch(
            f"/api/v1/staff/{staff['id']}", json={"is_active": False}, cookies=cookies
        )

    assert response.status_code == 200
    assert response.json()["is_active"] is False


async def test_deactivating_a_staff_with_no_appointments_still_works(
    session_factory: async_sessionmaker,
) -> None:
    """No regresión: la mayoría de staff NO tiene ninguna cita todavía — el
    nuevo chequeo (lock + conteo) no debe bloquear ese camino feliz, que es
    el que ya cubría `test_create_list_and_update_staff`. Se repite aquí
    explícito porque ahora pasa por el branch con lock (`is_active is
    False`), no por el branch viejo sin lock."""
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        cookies = await _login_cookies(client, email)
        staff = client.post(
            "/api/v1/staff", json={"full_name": "Sin citas"}, cookies=cookies
        ).json()

        response = client.patch(
            f"/api/v1/staff/{staff['id']}", json={"is_active": False}, cookies=cookies
        )

    assert response.status_code == 200
    assert response.json()["is_active"] is False


async def test_concurrent_deactivation_of_different_staff_is_isolated(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    """Concurrencia (mismo patrón que
    `test_admin_services.py::test_concurrent_deactivation_is_serialized_by_a_row_lock`,
    con `asyncio.gather`), pero adaptado a una regla DISTINTA: a diferencia
    de Services (conteo GLOBAL por negocio, por eso ESE test puede exigir
    "al menos uno de los dos debe chocar"), la regla de Staff es POR
    PROFESIONAL — dos profesionales DISTINTOS, cada uno con su propia cita
    viva, deben chocar los DOS, sin importar la concurrencia ni compartir
    ningún lock entre sí (el lock de `_lock_and_has_active_appointments`
    está scopeado a `staff_id`, nunca al negocio completo) — ver el
    docstring de esa función para la explicación completa de por qué esta
    regla no necesita (ni debe) lockear las filas de OTRO staff."""
    business_id, _admin_id, _email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )

    async with session_factory() as setup_session:
        staff_a = await staff_app.create_staff(
            setup_session, business_id, full_name="Staff A", cal_com_user_id=None
        )
        staff_b = await staff_app.create_staff(
            setup_session, business_id, full_name="Staff B", cal_com_user_id=None
        )

    service_id = await db_conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes) "
        "VALUES ($1, 'Servicio', 30) RETURNING id",
        business_id,
    )
    customer_id = await db_conn.fetchval(
        "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
        business_id,
        f"+57300{uuid.uuid4().int % 10_000_000:07d}",
    )
    base_start = datetime.now(timezone.utc) + timedelta(days=1)
    for offset_hours, staff_id in enumerate((staff_a.id, staff_b.id)):
        await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=service_id,
            status="confirmed",
            starts_at=base_start + timedelta(hours=offset_hours),
        )

    async def _deactivate(staff_id: uuid.UUID) -> str:
        async with session_factory() as session:
            try:
                await staff_app.update_staff(session, business_id, staff_id, is_active=False)
            except StaffHasActiveAppointmentsError:
                return "conflict"
            return "ok"

    results = await asyncio.gather(_deactivate(staff_a.id), _deactivate(staff_b.id))

    assert results == ["conflict", "conflict"], (
        "cada staff tiene su PROPIA cita viva -> los DOS deben chocar con el 409, "
        "sin importar el orden de ejecución concurrente ni interferencia cruzada "
        "entre los locks de staff_id distintos."
    )


async def test_concurrent_deactivation_attempts_on_the_same_staff_are_consistent(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    """Dos requests CONCURRENTES intentando desactivar el MISMO staff (que
    tiene una cita viva) — el lock bloqueante no debe producir ni un
    deadlock ni un resultado inconsistente: los DOS deben chocar con el
    409, y la fila `staff` debe seguir activa después de que ambas
    terminen (ninguna "se escapa" por una lectura no lockeada intercalada
    con la otra)."""
    business_id, _admin_id, _email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )

    async with session_factory() as setup_session:
        staff = await staff_app.create_staff(
            setup_session, business_id, full_name="Staff compartido", cal_com_user_id=None
        )

    service_id = await db_conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes) "
        "VALUES ($1, 'Servicio', 30) RETURNING id",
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
        staff_id=staff.id,
        customer_id=customer_id,
        service_id=service_id,
        status="confirmed",
        starts_at=datetime.now(timezone.utc) + timedelta(days=1),
    )

    async def _deactivate() -> str:
        async with session_factory() as session:
            try:
                await staff_app.update_staff(session, business_id, staff.id, is_active=False)
            except StaffHasActiveAppointmentsError:
                return "conflict"
            return "ok"

    results = await asyncio.gather(_deactivate(), _deactivate())

    assert results == ["conflict", "conflict"]

    async with session_factory() as session:
        row = await session.get(Staff, staff.id)
        assert row.is_active is True


async def test_staff_deactivation_races_appointment_cancellation_without_corruption(
    session_factory: async_sessionmaker, db_conn: "asyncpg.Connection"  # noqa: F821
) -> None:
    """Carrera real contra un escritor EXTERNO (no otra llamada a
    `update_staff`): mientras una request desactiva el staff, otra
    (simulando `cancellation_use_case`) cancela la ÚNICA cita viva que lo
    referencia, al mismo tiempo. El lock `FOR UPDATE` sobre la fila de la
    cita serializa frente a CUALQUIER escritor que también la toque (no
    solo frente a otra llamada a `update_staff`) — sin importar cuál de
    las dos operaciones gane la carrera, el estado final nunca debe quedar
    corrupto: JAMÁS "staff inactivo CON una cita todavía
    pending_provider/confirmed referenciándolo".

    Rediseño (hallazgo del juez, CRÍTICO): la versión anterior lanzaba
    `_deactivate()` y un `_cancel()` que comiteaba 'cancelled' de forma
    INCONDICIONAL (sin chocar nunca, sin lock propio) vía `asyncio.gather`
    y solo miraba el estado final — `is_corrupted` quedaba
    ESTRUCTURALMENTE en `False` con o sin el `.with_for_update()` de
    producción, porque `_cancel()` siempre terminaba dejando la cita en
    'cancelled' tarde o temprano (QA lo confirmó quitando el
    `.with_for_update()` y viendo el test seguir en verde 5/5 veces): la
    segunda mitad del AND (`appointment.status in (...)`) casi nunca era
    cierta, sin importar qué tan mal se comportara el lock.

    Esta versión prueba el LOCK en sí, no un resultado derivado de un
    timing no determinista: la fase 1 abre una transacción manual que
    llama DIRECTO a las funciones de producción
    `staff_service._lock_owned_staff` + `_lock_and_has_active_appointments`
    (las mismas que usa `update_staff`, con su `.with_for_update()` real)
    y la mantiene abierta SIN COMMIT, señalizando con un `asyncio.Event`
    en cuanto el lock ya está tomado. Mientras sigue abierta, un escritor
    EXTERNO (conexión `asyncpg` independiente, el mismo `UPDATE` que
    haría `cancellation_use_case`) intenta tocar la MISMA fila con un
    `lock_timeout` corto — si el lock de producción es real, Postgres
    DEBE rechazarlo con `lock_not_available` (55P03); si alguien borra el
    `.with_for_update()` de `_lock_and_has_active_appointments`, nada
    bloquea al escritor externo y la aserción de abajo falla de inmediato.
    La fase 2 ejercita el flujo real completo (`update_staff`) en las dos
    secuencias posibles (cita todavía viva -> 409 sin tocar nada; cita ya
    cancelada -> desactiva sin chocar) para cerrar también el invariante
    de "no corrupción" de punta a punta."""
    import asyncpg

    business_id, _admin_id, _email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )

    async with session_factory() as setup_session:
        staff = await staff_app.create_staff(
            setup_session, business_id, full_name="Staff en carrera", cal_com_user_id=None
        )

    service_id = await db_conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes) "
        "VALUES ($1, 'Servicio', 30) RETURNING id",
        business_id,
    )
    customer_id = await db_conn.fetchval(
        "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
        business_id,
        f"+57300{uuid.uuid4().int % 10_000_000:07d}",
    )
    appointment_id = await _insert_appointment(
        db_conn,
        business_id=business_id,
        staff_id=staff.id,
        customer_id=customer_id,
        service_id=service_id,
        status="confirmed",
        starts_at=datetime.now(timezone.utc) + timedelta(days=1),
    )

    # --- Fase 1: probar que el lock de producción BLOQUEA de verdad ---
    lock_acquired = asyncio.Event()
    writer_done = asyncio.Event()
    writer_outcome: dict[str, bool] = {}

    async def _hold_the_production_lock() -> None:
        """Llama DIRECTO a las funciones de producción (no una copia
        reescrita) y mantiene la transacción abierta sin commit hasta que
        el escritor externo termine su intento — así ese intento corre
        MIENTRAS el lock sigue vivo, no después."""
        async with session_factory() as session:
            async with session.begin():
                locked_staff = await staff_app._lock_owned_staff(session, business_id, staff.id)
                has_active = await staff_app._lock_and_has_active_appointments(
                    session, locked_staff.id
                )
                assert has_active is True, "setup bug: debería haber una cita viva"
                lock_acquired.set()
                await writer_done.wait()
            # Salir de `session.begin()` hace COMMIT acá -> libera el lock.

    async def _concurrent_writer_with_short_lock_timeout() -> None:
        """El escritor EXTERNO real (mismo `UPDATE` directo que
        `cancellation_use_case` haría) — con `lock_timeout` corto para
        PROBAR, no asumir, que choca contra el lock de arriba."""
        await lock_acquired.wait()
        try:
            async with db_conn.transaction():
                await db_conn.execute("SET LOCAL lock_timeout = '500ms'")
                await db_conn.execute(
                    "UPDATE appointments SET status = 'cancelled' WHERE id = $1",
                    appointment_id,
                )
            writer_outcome["blocked"] = False
        except asyncpg.exceptions.LockNotAvailableError:
            writer_outcome["blocked"] = True
        finally:
            writer_done.set()

    await asyncio.gather(
        _hold_the_production_lock(), _concurrent_writer_with_short_lock_timeout()
    )

    assert writer_outcome.get("blocked") is True, (
        "el UPDATE externo NO chocó contra el lock de producción — si alguien "
        "quitó el `.with_for_update()` de "
        "`staff_service._lock_and_has_active_appointments`, este es exactamente "
        "el escenario que debía fallar."
    )

    # Con el lock ya liberado (A hizo commit arriba), la cita sigue
    # 'confirmed' (el UPDATE externo nunca llegó a aplicarse) y el staff
    # sigue activo (A solo LEYÓ).
    async with session_factory() as session:
        from infrastructure.db.models import Appointment

        appointment_row = await session.get(Appointment, appointment_id)
        staff_row = await session.get(Staff, staff.id)

    assert appointment_row.status == "confirmed"
    assert staff_row.is_active is True

    # --- Fase 2: las dos secuencias legítimas del flujo real completo ---
    # 2a) con la cita todavía viva, `update_staff` real debe rechazar la
    # desactivación — ni staff ni cita quedan corruptos.
    async with session_factory() as session:
        with pytest.raises(StaffHasActiveAppointmentsError):
            await staff_app.update_staff(session, business_id, staff.id, is_active=False)

    async with session_factory() as session:
        staff_row = await session.get(Staff, staff.id)
    assert staff_row.is_active is True

    # 2b) si el escritor externo SÍ llega a cancelar (lock ya libre, sin
    # carrera), `update_staff` ya puede desactivar sin chocar — la otra
    # mitad legítima del mismo invariante.
    async with session_factory() as session:
        from infrastructure.db.models import Appointment

        await session.execute(
            Appointment.__table__.update()
            .where(Appointment.id == appointment_id)
            .values(status="cancelled")
        )
        await session.commit()

    async with session_factory() as session:
        updated_staff = await staff_app.update_staff(
            session, business_id, staff.id, is_active=False
        )
    assert updated_staff.is_active is False
