"""Tests de integración REALES de los invariantes críticos de
`migrations/versions/0001_initial.py` — antes solo se habían verificado A
MANO, una vez, con un cluster Postgres desechable (violación de REGLA #9:
"lo que hay que recordarlo para no romperlo es un test, no una nota").

Corren contra un Postgres real (ver `conftest.py`: cluster desechable vía
`initdb`/`pg_ctl`, migrado con `alembic upgrade head`), no contra mocks — un
mock de `asyncpg`/SQLAlchemy no puede fallar por un `EXCLUDE USING gist` o un
índice funcional `UNIQUE (lower(email))`, porque esa lógica vive en Postgres,
no en Python.

Marcados `@pytest.mark.integration` (registrado en pyproject.toml) para que
se puedan filtrar con `-m integration` o `-m "not integration"`. Pensados
como la suite que corre en CI (GitHub Actions, Linux — ver README,
"Limitaciones conocidas de este entorno"), pero en esta máquina Windows
SÍ corrieron de verdad: ver conftest.py para por qué se usa asyncpg
(driver real de producción) y no el workaround de psycopg3 que pedía la
tarea original.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.db.models import Appointment, BusinessProfile, Customer, Service, Staff

pytestmark = pytest.mark.integration


async def _seed_business_staff_service(
    conn: asyncpg.Connection,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Crea la cadena de FKs mínima para poder insertar una cita:
    business_profile -> staff, services. Cada test llama esto con su propia
    conexión/datos, así que distintos tests nunca comparten `staff_id`."""
    business_id = await conn.fetchval(
        "INSERT INTO business_profile (name) VALUES ($1) RETURNING id",
        f"Test Biz {uuid.uuid4()}",
    )
    staff_id = await conn.fetchval(
        "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff de prueba') "
        "RETURNING id",
        business_id,
    )
    service_id = await conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes) "
        "VALUES ($1, 'Servicio de prueba', 30) RETURNING id",
        business_id,
    )
    return business_id, staff_id, service_id


async def _insert_customer(conn: asyncpg.Connection, business_id: uuid.UUID) -> uuid.UUID:
    return await conn.fetchval(
        "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) "
        "RETURNING id",
        business_id,
        f"+57300{uuid.uuid4().int % 10_000_000:07d}",
    )


async def _insert_appointment(
    conn: asyncpg.Connection,
    *,
    business_id: uuid.UUID,
    staff_id: uuid.UUID,
    customer_id: uuid.UUID,
    service_id: uuid.UUID,
    starts_at: datetime,
    ends_at: datetime,
) -> uuid.UUID:
    return await conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at)
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        starts_at,
        ends_at,
    )


class TestAppointmentsExcludeConstraint:
    """Invariante central del sistema (ver domain/errors.py::
    SlotNoLongerAvailableError y README → "Idempotencia de booking_create"):
    dos citas del MISMO staff no pueden solaparse en el tiempo, salvo que una
    esté cancelada/fallida."""

    async def test_overlapping_slot_same_staff_is_rejected(
        self, db_conn: asyncpg.Connection
    ) -> None:
        business_id, staff_id, service_id = await _seed_business_staff_service(db_conn)
        customer_a = await _insert_customer(db_conn, business_id)
        customer_b = await _insert_customer(db_conn, business_id)

        first_appt = await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_a,
            service_id=service_id,
            starts_at=datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc),
            ends_at=datetime(2026, 11, 1, 10, 30, tzinfo=timezone.utc),
        )
        assert first_appt is not None

        with pytest.raises(asyncpg.PostgresError) as exc_info:
            await _insert_appointment(
                db_conn,
                business_id=business_id,
                staff_id=staff_id,
                customer_id=customer_b,
                service_id=service_id,
                starts_at=datetime(2026, 11, 1, 10, 15, tzinfo=timezone.utc),
                ends_at=datetime(2026, 11, 1, 10, 45, tzinfo=timezone.utc),
            )
        # 23P01 = exclusion_violation (SQLSTATE real de Postgres para un
        # EXCLUDE constraint chocado) — no basta con "lanzó algo", tiene que
        # ser ESTE código, o el test podría pasar por la razón equivocada.
        assert exc_info.value.sqlstate == "23P01"

    async def test_overlapping_slot_is_allowed_after_cancelling_the_first(
        self, db_conn: asyncpg.Connection
    ) -> None:
        business_id, staff_id, service_id = await _seed_business_staff_service(db_conn)
        customer_a = await _insert_customer(db_conn, business_id)
        customer_b = await _insert_customer(db_conn, business_id)

        first_appt = await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_a,
            service_id=service_id,
            starts_at=datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc),
            ends_at=datetime(2026, 11, 2, 10, 30, tzinfo=timezone.utc),
        )

        await db_conn.execute(
            "UPDATE appointments SET status = 'cancelled' WHERE id = $1", first_appt
        )

        second_appt = await _insert_appointment(
            db_conn,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_b,
            service_id=service_id,
            starts_at=datetime(2026, 11, 2, 10, 15, tzinfo=timezone.utc),
            ends_at=datetime(2026, 11, 2, 10, 45, tzinfo=timezone.utc),
        )
        assert second_appt is not None
        assert second_appt != first_appt


class TestIdempotencyKeyAtomicClaim:
    """`INSERT ... ON CONFLICT (key) DO NOTHING RETURNING key` es el claim
    atómico que REGLA #9 exige probar: si dos requests (o un reintento)
    compiten por la misma key, solo UNA puede "ganar" el claim."""

    async def test_second_claim_with_same_key_returns_no_rows(
        self, db_conn: asyncpg.Connection
    ) -> None:
        key = f"booking-{uuid.uuid4()}"

        first_claim = await db_conn.fetch(
            "INSERT INTO idempotency_keys (key, scope) VALUES ($1, 'booking_create') "
            "ON CONFLICT (key) DO NOTHING RETURNING key",
            key,
        )
        assert len(first_claim) == 1

        second_claim = await db_conn.fetch(
            "INSERT INTO idempotency_keys (key, scope) VALUES ($1, 'booking_create') "
            "ON CONFLICT (key) DO NOTHING RETURNING key",
            key,
        )
        assert len(second_claim) == 0


class TestAppointmentOrmInsert:
    """Regresión del bug confirmado contra Postgres real: `Appointment.time_range`
    (infrastructure/db/models.py) estaba mapeada con `insert_default=None` en
    vez de `sqlalchemy.Computed(...)`. SQLAlchemy traducía eso en un INSERT
    que mandaba `time_range = NULL` explícito, y Postgres rechaza cualquier
    valor explícito (incluido NULL) en una columna `GENERATED ALWAYS AS (...)
    STORED` con `asyncpg.exceptions.GeneratedAlwaysError`.

    Los tests de arriba (`_insert_appointment`) insertan con SQL crudo vía
    asyncpg, sin pasar nunca por el Unit of Work del ORM — por eso nunca
    detectaron el bug. Este test inserta el `Appointment` vía el ORM real
    (`AsyncSession.add(...)` + `await session.flush()`), el mismo camino que
    usará el código de aplicación en producción."""

    async def test_insert_appointment_via_orm_populates_time_range(
        self, db_session: AsyncSession
    ) -> None:
        starts_at = datetime(2026, 11, 3, 9, 0, tzinfo=timezone.utc)
        ends_at = datetime(2026, 11, 3, 9, 30, tzinfo=timezone.utc)

        business = BusinessProfile(name=f"Test Biz {uuid.uuid4()}")
        db_session.add(business)
        await db_session.flush()

        staff = Staff(business_id=business.id, full_name="Staff ORM")
        service = Service(
            business_id=business.id, name="Servicio ORM", duration_minutes=30
        )
        customer = Customer(
            business_id=business.id,
            whatsapp_phone=f"+57300{uuid.uuid4().int % 10_000_000:07d}",
        )
        db_session.add_all([staff, service, customer])
        await db_session.flush()

        appointment = Appointment(
            business_id=business.id,
            staff_id=staff.id,
            customer_id=customer.id,
            service_id=service.id,
            starts_at=starts_at,
            ends_at=ends_at,
        )
        db_session.add(appointment)
        # Antes del fix: esto reventaba con
        # asyncpg.exceptions.GeneratedAlwaysError.
        await db_session.flush()
        await db_session.refresh(appointment)

        assert appointment.time_range is not None
        assert appointment.time_range.lower == starts_at
        assert appointment.time_range.upper == ends_at


class TestAdminUserEmailCaseInsensitiveUniqueness:
    """`idx_admin_users_email_lower` (índice funcional UNIQUE sobre
    lower(email)) — dos admins del mismo negocio no pueden registrarse con
    el mismo email en mayúsculas/minúsculas distintas."""

    async def test_same_email_different_case_is_rejected(
        self, db_conn: asyncpg.Connection
    ) -> None:
        business_id = await db_conn.fetchval(
            "INSERT INTO business_profile (name) VALUES ($1) RETURNING id",
            f"Test Biz {uuid.uuid4()}",
        )
        local_part = uuid.uuid4().hex[:12]

        await db_conn.execute(
            "INSERT INTO admin_users (business_id, email, password_hash) "
            "VALUES ($1, $2, 'hash')",
            business_id,
            f"Owner-{local_part}@Example.com",
        )

        with pytest.raises(asyncpg.PostgresError) as exc_info:
            await db_conn.execute(
                "INSERT INTO admin_users (business_id, email, password_hash) "
                "VALUES ($1, $2, 'hash')",
                business_id,
                f"owner-{local_part}@example.com",
            )
        # 23505 = unique_violation (SQLSTATE real para un índice/constraint
        # UNIQUE chocado) sobre idx_admin_users_email_lower.
        assert exc_info.value.sqlstate == "23505"
