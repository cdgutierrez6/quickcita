"""RFC-004 (`ExecuteCancellationEffect`) / RFC-008a: `CancellationUseCase`
contra Postgres real — el invariante que importa es que cancelar SIEMPRE
deja `appointments.status='cancelled'` Y los `reminder_log` pendientes de
esa cita en `skipped_cancelled`, en la misma operación; nunca uno sin el
otro.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import asyncpg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from application.cancellation_use_case import (
    AppointmentNotCancellableError,
    AppointmentNotFoundError,
    CancellationUseCase,
)
from application.reminder_service import create_reminders_for_appointment
from domain.errors import CalComError
from infrastructure.db.models import Appointment, ReminderLog
from tests.fakes import FakeBookingProvider
from tests.integration.conftest import seed_business_staff_service, seed_customer

pytestmark = pytest.mark.integration

_FAR_FUTURE = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)


async def _insert_confirmed_appointment(
    db_conn: asyncpg.Connection,
    *,
    business_id,
    staff_id,
    customer_id,
    service_id,
    booking_uid: str,
    starts_at: datetime = _FAR_FUTURE,
):
    return await db_conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at,
             status, cal_com_booking_uid)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed', $7)
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        starts_at,
        starts_at + timedelta(minutes=30),
        booking_uid,
    )


async def test_cancel_confirmed_appointment_cancels_booking_and_skips_reminders(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    booking_uid = f"fake-booking-{uuid.uuid4()}"
    appointment_id = await _insert_confirmed_appointment(
        db_conn,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        booking_uid=booking_uid,
    )

    async with session_factory() as session:
        await create_reminders_for_appointment(
            session, appointment_id=appointment_id, business_id=business_id, starts_at=_FAR_FUTURE
        )

    provider = FakeBookingProvider()
    use_case = CancellationUseCase(session_factory, provider)

    await use_case.cancel_appointment(appointment_id)

    assert booking_uid in provider.cancelled_booking_uids

    async with session_factory() as session:
        appointment = await session.get(Appointment, appointment_id)
        assert appointment.status == "cancelled"

        reminders = (
            await session.execute(
                select(ReminderLog).where(ReminderLog.appointment_id == appointment_id)
            )
        ).scalars().all()
        assert len(reminders) == 2
        assert all(r.status == "skipped_cancelled" for r in reminders)


async def test_cancel_nonexistent_appointment_raises_not_found(
    session_factory: async_sessionmaker,
) -> None:
    use_case = CancellationUseCase(session_factory, FakeBookingProvider())
    with pytest.raises(AppointmentNotFoundError):
        await use_case.cancel_appointment(uuid.uuid4())


async def test_cancel_already_cancelled_appointment_raises_not_cancellable(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    appointment_id = await _insert_confirmed_appointment(
        db_conn,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        booking_uid=f"fake-booking-{uuid.uuid4()}",
    )
    async with session_factory() as session:
        appointment = await session.get(Appointment, appointment_id)
        appointment.status = "cancelled"
        await session.commit()

    use_case = CancellationUseCase(session_factory, FakeBookingProvider())
    with pytest.raises(AppointmentNotCancellableError):
        await use_case.cancel_appointment(appointment_id)


async def test_provider_cancel_failure_leaves_local_state_untouched(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    booking_uid = f"fake-booking-{uuid.uuid4()}"
    appointment_id = await _insert_confirmed_appointment(
        db_conn,
        business_id=business_id,
        staff_id=staff_id,
        customer_id=customer_id,
        service_id=service_id,
        booking_uid=booking_uid,
    )

    class _AlwaysFailsCancel(FakeBookingProvider):
        async def cancel_booking(self, booking_uid: str) -> None:  # type: ignore[override]
            raise CalComError("Cal.com no respondió")

    use_case = CancellationUseCase(session_factory, _AlwaysFailsCancel())
    with pytest.raises(CalComError):
        await use_case.cancel_appointment(appointment_id)

    async with session_factory() as session:
        appointment = await session.get(Appointment, appointment_id)
        # Sigue 'confirmed': no se cerró nada local si Cal.com no confirmó.
        assert appointment.status == "confirmed"
