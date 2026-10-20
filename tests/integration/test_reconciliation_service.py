"""RFC-008b (función, sin el cron): `reconcile_pending_appointments` contra
Postgres real. El escenario que importa: una cita quedó `pending_provider`
"vieja" porque el proceso murió entre el PASO 2 (Cal.com ya la creó) y el
PASO 3 (cerrar localmente) — la reconciliación debe encontrarla vía
`find_booking_by_metadata` y cerrarla como si el PASO 3 original hubiera
corrido bien, incluyendo crear sus recordatorios."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import asyncpg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from application.reconciliation_service import reconcile_pending_appointments
from domain.value_objects import BookingResult
from infrastructure.db.models import Appointment, IdempotencyKey, ReminderLog
from tests.fakes import FakeBookingProvider
from tests.integration.conftest import seed_business_staff_service, seed_customer

pytestmark = pytest.mark.integration

_STARTS_AT = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)


async def _insert_stale_pending_appointment(
    db_conn: asyncpg.Connection,
    *,
    business_id,
    staff_id,
    customer_id,
    service_id,
    idempotency_key: str,
    created_at_minutes_ago: int,
):
    return await db_conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at,
             status, idempotency_key, created_at)
        VALUES ($1, $2, $3, $4, $5, $6, 'pending_provider', $7,
                now() - ($8 || ' minutes')::interval)
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        _STARTS_AT,
        _STARTS_AT + timedelta(minutes=30),
        idempotency_key,
        str(created_at_minutes_ago),
    )


async def test_confirms_when_calcom_already_has_the_booking(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    idempotency_key = f"booking-{uuid.uuid4()}"
    await db_conn.execute(
        "INSERT INTO idempotency_keys (key, scope) VALUES ($1, 'booking_create')",
        idempotency_key,
    )
    appointment_id = await _insert_stale_pending_appointment(
        db_conn,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        idempotency_key=idempotency_key,
        created_at_minutes_ago=30,
    )

    provider = FakeBookingProvider()
    provider.bookings["calcom-real-uid"] = BookingResult(
        booking_uid="calcom-real-uid",
        status="accepted",
        starts_at=_STARTS_AT,
        ends_at=_STARTS_AT + timedelta(minutes=30),
        metadata={"idempotency_key": idempotency_key},
    )

    summary = await reconcile_pending_appointments(
        session_factory, provider, older_than=timedelta(minutes=10)
    )

    assert summary.examined == 1
    assert summary.confirmed == 1
    assert summary.failed == 0

    async with session_factory() as session:
        appointment = await session.get(Appointment, appointment_id)
        assert appointment.status == "confirmed"
        assert appointment.cal_com_booking_uid == "calcom-real-uid"

        cached_key = await session.get(IdempotencyKey, idempotency_key)
        assert cached_key.response is not None

        reminders = (
            await session.execute(
                select(ReminderLog).where(ReminderLog.appointment_id == appointment_id)
            )
        ).scalars().all()
        assert len(reminders) == 2


async def test_reminder_creation_failure_does_not_fail_reconciliation(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    """Fix must_fix #1: si `create_reminders_for_appointment` lanza DESPUÉS
    de que la cita ya quedó `confirmed` dentro de la reconciliación, eso ya
    es un hecho consumado — `reconcile_pending_appointments` debe seguir
    reportándola como `confirmed`, nunca marcarla `failed` por un error del
    recordatorio. También se alerta (RFC-011)."""
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    idempotency_key = f"booking-{uuid.uuid4()}"
    await db_conn.execute(
        "INSERT INTO idempotency_keys (key, scope) VALUES ($1, 'booking_create')",
        idempotency_key,
    )
    appointment_id = await _insert_stale_pending_appointment(
        db_conn,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        idempotency_key=idempotency_key,
        created_at_minutes_ago=30,
    )

    provider = FakeBookingProvider()
    provider.bookings["calcom-real-uid-2"] = BookingResult(
        booking_uid="calcom-real-uid-2",
        status="accepted",
        starts_at=_STARTS_AT,
        ends_at=_STARTS_AT + timedelta(minutes=30),
        metadata={"idempotency_key": idempotency_key},
    )

    with (
        patch(
            "application.reconciliation_service.create_reminders_for_appointment",
            side_effect=RuntimeError("fallo simulado creando recordatorios"),
        ),
        patch("application.reconciliation_service.send_alert_email") as mock_alert,
    ):
        summary = await reconcile_pending_appointments(
            session_factory, provider, older_than=timedelta(minutes=10)
        )

    # La reconciliación reporta la cita como confirmada (no se cuenta como
    # `failed` por un error que ocurrió al crear los recordatorios).
    assert summary.confirmed == 1
    assert summary.failed == 0
    mock_alert.assert_called_once()
    assert "recordatorios" in mock_alert.call_args.kwargs["subject"].lower()

    async with session_factory() as session:
        appointment = await session.get(Appointment, appointment_id)
        assert appointment.status == "confirmed"


async def test_marks_failed_and_frees_key_when_calcom_never_has_it(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    idempotency_key = f"booking-{uuid.uuid4()}"
    await db_conn.execute(
        "INSERT INTO idempotency_keys (key, scope) VALUES ($1, 'booking_create')",
        idempotency_key,
    )
    appointment_id = await _insert_stale_pending_appointment(
        db_conn,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        idempotency_key=idempotency_key,
        created_at_minutes_ago=30,
    )

    provider = FakeBookingProvider()  # sin bookings seedeados -> nunca la encuentra

    summary = await reconcile_pending_appointments(
        session_factory, provider, older_than=timedelta(minutes=10)
    )

    assert summary.confirmed == 0
    assert summary.failed == 1

    async with session_factory() as session:
        appointment = await session.get(Appointment, appointment_id)
        assert appointment.status == "failed"
        assert await session.get(IdempotencyKey, idempotency_key) is None


async def test_ignores_appointments_newer_than_the_threshold(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    idempotency_key = f"booking-{uuid.uuid4()}"
    await db_conn.execute(
        "INSERT INTO idempotency_keys (key, scope) VALUES ($1, 'booking_create')",
        idempotency_key,
    )
    await _insert_stale_pending_appointment(
        db_conn,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        idempotency_key=idempotency_key,
        created_at_minutes_ago=2,  # recién creada, todavía dentro de la ventana normal
    )

    summary = await reconcile_pending_appointments(
        session_factory, FakeBookingProvider(), older_than=timedelta(minutes=10)
    )

    assert summary.examined == 0
    assert summary.confirmed == 0
    assert summary.failed == 0
