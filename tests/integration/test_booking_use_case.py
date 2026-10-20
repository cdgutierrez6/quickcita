"""RFC-003/RFC-008a: `BookingUseCase.create_appointment` contra Postgres
real — los 3 invariantes que importan de verdad (PASO 0/1/3 del README) no
se pueden probar con una DB mockeada: el EXCLUDE constraint, el claim
atómico de `idempotency_keys` y el ciclo de vida completo de `appointments`
son comportamiento de Postgres, no de Python.

Usa `FakeBookingProvider` (`tests/fakes.py`) como la pata externa (Cal.com)
— el PASO 2 real contra Cal.com se prueba por separado en
`tests/test_calcom_client.py` con HTTP mockeado; aquí lo que importa es que
`BookingUseCase` orquesta los 4 pasos en el orden correcto.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import asyncpg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from application.booking_use_case import BookingUseCase
from domain.errors import IdempotentRequestInFlightError, SlotNoLongerAvailableError
from domain.value_objects import TimeSlot
from infrastructure.db.models import Appointment, IdempotencyKey, ReminderLog
from tests.fakes import FakeBookingProvider
from tests.integration.conftest import seed_business_staff_service, seed_customer

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


async def test_happy_path_confirms_appointment_and_creates_reminders(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    slot = TimeSlot(staff_id=staff_id, starts_at=_NOW, ends_at=_NOW + timedelta(minutes=30))

    provider = FakeBookingProvider()
    use_case = BookingUseCase(session_factory, provider)

    outcome = await use_case.create_appointment(
        idempotency_key=f"booking-{uuid.uuid4()}",
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        customer_name="Juanita Pérez",
        customer_phone="+573001234567",
        slot=slot,
    )

    assert outcome.status == "confirmed"
    assert outcome.was_cached is False
    assert len(provider.create_booking_calls) == 1

    async with session_factory() as session:
        appointment = await session.get(Appointment, outcome.appointment_id)
        assert appointment is not None
        assert appointment.status == "confirmed"
        assert appointment.cal_com_booking_uid == outcome.booking_uid

        reminders = (
            await session.execute(
                select(ReminderLog).where(ReminderLog.appointment_id == outcome.appointment_id)
            )
        ).scalars().all()
        # starts_at está muy en el futuro respecto a "ahora real" -> ambos
        # recordatorios (h24, h2) se crean.
        assert len(reminders) == 2


async def test_reminder_creation_failure_does_not_fail_the_booking(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    """Fix must_fix #1: si `create_reminders_for_appointment` lanza DESPUÉS
    de que PASO 3 ya comiteó `appointments.status='confirmed'`, el booking
    es un hecho consumado — `create_appointment` debe reportar éxito igual,
    nunca propagar la excepción del recordatorio como si el booking hubiera
    fallado. También se alerta (RFC-011) en vez de solo tragarse el error."""
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    slot = TimeSlot(staff_id=staff_id, starts_at=_NOW, ends_at=_NOW + timedelta(minutes=30))

    provider = FakeBookingProvider()
    use_case = BookingUseCase(session_factory, provider)

    with (
        patch(
            "application.booking_use_case.create_reminders_for_appointment",
            side_effect=RuntimeError("fallo simulado creando recordatorios"),
        ),
        patch("application.booking_use_case.send_alert_email") as mock_alert,
    ):
        outcome = await use_case.create_appointment(
            idempotency_key=f"booking-{uuid.uuid4()}",
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=service_id,
            customer_name="Juanita Pérez",
            customer_phone="+573001234567",
            slot=slot,
        )

    # El booking reporta éxito (no se relanza la excepción del recordatorio).
    assert outcome.status == "confirmed"
    mock_alert.assert_called_once()
    assert "recordatorios" in mock_alert.call_args.kwargs["subject"].lower()

    async with session_factory() as session:
        appointment = await session.get(Appointment, outcome.appointment_id)
        assert appointment is not None
        assert appointment.status == "confirmed"


async def test_retry_with_same_idempotency_key_returns_cached_response(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    slot = TimeSlot(staff_id=staff_id, starts_at=_NOW, ends_at=_NOW + timedelta(minutes=30))
    key = f"booking-{uuid.uuid4()}"

    provider = FakeBookingProvider()
    use_case = BookingUseCase(session_factory, provider)

    first = await use_case.create_appointment(
        idempotency_key=key,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        customer_name="Cliente Uno",
        customer_phone="+573009999999",
        slot=slot,
    )

    second = await use_case.create_appointment(
        idempotency_key=key,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        customer_name="Cliente Uno",
        customer_phone="+573009999999",
        slot=slot,
    )

    assert second.was_cached is True
    assert second.appointment_id == first.appointment_id
    assert second.booking_uid == first.booking_uid
    # El reintento NUNCA debe haber llamado de nuevo a Cal.com.
    assert len(provider.create_booking_calls) == 1


async def test_in_flight_claim_without_response_raises_processing_error(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    """Simula el estado "entre PASO 0 y PASO 3": alguien ya reclamó la key
    pero todavía no cerró la transacción con una `response`."""
    key = f"booking-{uuid.uuid4()}"
    await db_conn.execute(
        "INSERT INTO idempotency_keys (key, scope) VALUES ($1, 'booking_create')", key
    )

    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    slot = TimeSlot(staff_id=staff_id, starts_at=_NOW, ends_at=_NOW + timedelta(minutes=30))

    use_case = BookingUseCase(session_factory, FakeBookingProvider())
    with pytest.raises(IdempotentRequestInFlightError):
        await use_case.create_appointment(
            idempotency_key=key,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=service_id,
            customer_name="Cliente",
            customer_phone="+573000000000",
            slot=slot,
        )


async def test_overlapping_slot_raises_slot_taken_and_deletes_orphaned_claim(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_a = await seed_customer(db_conn, business_id)
    customer_b = await seed_customer(db_conn, business_id)

    # Cita ya existente y confirmada para ese staff en ese horario (creada
    # directo en SQL, sin pasar por el use case — solo nos importa que
    # OCUPE el slot).
    await db_conn.execute(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at, status)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed')
        """,
        business_id,
        staff_id,
        customer_a,
        service_id,
        _NOW,
        _NOW + timedelta(minutes=30),
    )

    overlapping_slot = TimeSlot(
        staff_id=staff_id,
        starts_at=_NOW + timedelta(minutes=10),
        ends_at=_NOW + timedelta(minutes=40),
    )
    key = f"booking-{uuid.uuid4()}"
    use_case = BookingUseCase(session_factory, FakeBookingProvider())

    with pytest.raises(SlotNoLongerAvailableError):
        await use_case.create_appointment(
            idempotency_key=key,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_b,
            service_id=service_id,
            customer_name="Cliente B",
            customer_phone="+573001111111",
            slot=overlapping_slot,
        )

    # El claim huérfano de PASO 0 se borró — un reintento legítimo
    # (p. ej. eligiendo otro horario) debe poder volver a usar la misma key.
    async with session_factory() as session:
        remaining = await session.get(IdempotencyKey, key)
        assert remaining is None


async def test_provider_failure_marks_appointment_failed_and_frees_the_key(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    slot = TimeSlot(staff_id=staff_id, starts_at=_NOW, ends_at=_NOW + timedelta(minutes=30))
    key = f"booking-{uuid.uuid4()}"

    provider = FakeBookingProvider(fail_create_booking=True)
    use_case = BookingUseCase(session_factory, provider)

    from domain.errors import CalComError

    with pytest.raises(CalComError):
        await use_case.create_appointment(
            idempotency_key=key,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=service_id,
            customer_name="Cliente",
            customer_phone="+573002222222",
            slot=slot,
        )

    async with session_factory() as session:
        # El idempotency_key se desasoció (SET NULL) al borrar la fila de
        # idempotency_keys, así que buscamos por business_id+staff_id en su
        # lugar.
        appointment = (
            await session.execute(
                select(Appointment).where(
                    Appointment.business_id == business_id, Appointment.staff_id == staff_id
                )
            )
        ).scalar_one()
        assert appointment.status == "failed"

        remaining_key = await session.get(IdempotencyKey, key)
        assert remaining_key is None
