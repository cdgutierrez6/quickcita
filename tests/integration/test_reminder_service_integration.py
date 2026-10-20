"""RFC-008a: partes de `application/reminder_service.py` que SÍ tocan
Postgres — creación de recordatorios, el claim `FOR UPDATE SKIP LOCKED`, y
el envío (vía `FakeMessagingProvider`, mismo fake que usan los tests de
`domain/conversation.py`)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import asyncpg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from application.reminder_service import (
    claim_due_reminders,
    create_reminders_for_appointment,
    send_due_reminders,
)
from infrastructure.db.models import ReminderLog
from tests.fakes import FakeMessagingProvider
from tests.integration.conftest import seed_business_staff_service, seed_customer

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


async def test_create_reminders_skips_offsets_already_in_the_past(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    appointment_id = await db_conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at, status)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed')
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        _NOW + timedelta(hours=3),  # solo faltan 3h: el recordatorio h24 ya no aplica
        _NOW + timedelta(hours=3, minutes=30),
    )

    async with session_factory() as session:
        created = await create_reminders_for_appointment(
            session,
            appointment_id=appointment_id,
            business_id=business_id,
            starts_at=_NOW + timedelta(hours=3),
            now=_NOW,
        )

    assert len(created) == 1  # solo h2 sobrevive


async def test_claim_due_reminders_marks_them_sending_and_skip_locked_prevents_double_claim(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    appointment_id = await db_conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at, status)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed')
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        _NOW + timedelta(hours=2),
        _NOW + timedelta(hours=2, minutes=30),
    )
    async with session_factory() as session:
        our_reminder_ids = set(
            await create_reminders_for_appointment(
                session,
                appointment_id=appointment_id,
                business_id=business_id,
                starts_at=_NOW + timedelta(hours=2),
                now=_NOW - timedelta(hours=23),  # para que el h24 también se cree
            )
        )
    assert len(our_reminder_ids) == 2

    due_at = _NOW + timedelta(minutes=1)  # ambos recordatorios ya están "debidos"

    # batch_size grande + filtrar por `our_reminder_ids` abajo: el cluster
    # Postgres es compartido por TODA la sesión de pytest (fixture de
    # sesión), así que otros tests ya pueden haber dejado sus propios
    # recordatorios "debidos" para este mismo `due_at" — este test verifica
    # el comportamiento de claim/SKIP LOCKED sobre SUS PROPIAS filas, no
    # que sea el único recordatorio pendiente en toda la base.
    async with session_factory() as session_one, session_factory() as session_two:
        claimed_by_one = await claim_due_reminders(session_one, due_at, batch_size=1000)
        claimed_by_two = await claim_due_reminders(session_two, due_at, batch_size=1000)

    claimed_by_one_ids = {r.id for r in claimed_by_one}
    claimed_by_two_ids = {r.id for r in claimed_by_two}

    assert our_reminder_ids <= claimed_by_one_ids
    assert our_reminder_ids.isdisjoint(claimed_by_two_ids)
    assert all(r.status == "sending" for r in claimed_by_one if r.id in our_reminder_ids)


async def test_send_due_reminders_marks_sent_via_messaging_provider(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    appointment_id = await db_conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at, status)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed')
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        _NOW + timedelta(hours=2),
        _NOW + timedelta(hours=2, minutes=30),
    )
    async with session_factory() as session:
        await create_reminders_for_appointment(
            session,
            appointment_id=appointment_id,
            business_id=business_id,
            starts_at=_NOW + timedelta(hours=2),
            now=_NOW - timedelta(hours=23),
        )

    # NOTA de aislamiento: `postgres_cluster` es un fixture de SESIÓN
    # compartido por TODA la corrida de pytest — otros módulos de test
    # pueden dejar sus propios recordatorios 'pending'/'retrying' ya
    # vencidos para este `now`. `batch_size` grande + revisar el resultado
    # filtrando por `appointment_id` propio (no por los totales de
    # `summary`) hace esta aserción correcta sin importar qué más haya en
    # la tabla cuando corre la suite completa.
    messaging = FakeMessagingProvider()
    async with session_factory() as session:
        summary = await send_due_reminders(
            session, messaging, now=_NOW + timedelta(minutes=1), batch_size=1000
        )

    assert summary.sent >= 2

    async with session_factory() as session:
        reminders = (
            await session.execute(
                select(ReminderLog).where(ReminderLog.appointment_id == appointment_id)
            )
        ).scalars().all()
        assert len(reminders) == 2
        assert all(r.status == "sent" for r in reminders)


async def test_send_due_reminders_retries_on_provider_failure(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id, staff_id, service_id = await seed_business_staff_service(db_conn)
    customer_id = await seed_customer(db_conn, business_id)
    appointment_id = await db_conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at, status)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed')
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        _NOW + timedelta(hours=2),
        _NOW + timedelta(hours=2, minutes=30),
    )
    async with session_factory() as session:
        await create_reminders_for_appointment(
            session,
            appointment_id=appointment_id,
            business_id=business_id,
            starts_at=_NOW + timedelta(hours=2),
            now=_NOW - timedelta(hours=23),
        )

    class _AlwaysFailsMessaging(FakeMessagingProvider):
        async def send_template(self, to, template_name, params):  # type: ignore[override]
            raise RuntimeError("WhatsApp caído")

    async with session_factory() as session:
        summary = await send_due_reminders(
            session, _AlwaysFailsMessaging(), now=_NOW + timedelta(minutes=1), batch_size=1000
        )

    assert summary.sent == 0
    assert summary.retrying >= 2

    async with session_factory() as session:
        reminders = (
            await session.execute(
                select(ReminderLog).where(ReminderLog.appointment_id == appointment_id)
            )
        ).scalars().all()
        assert len(reminders) == 2
        assert all(r.status == "retrying" for r in reminders)
        assert all(r.attempt_count == 1 for r in reminders)
        assert all(r.next_retry_at is not None for r in reminders)
