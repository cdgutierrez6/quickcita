"""RFC-008b (parcial): la FUNCIÓN de reconciliación, no el cron que la
invoca periódicamente — el scheduler real (mismo proceso que la API,
decisión de negocio #1 del README) es trabajo de una iteración posterior.
`reconcile_pending_appointments()` queda lista para que ese scheduler la
llame en un loop.

Por qué existe: entre el PASO 2 (llamar a Cal.com) y el PASO 3 (cerrar la
transacción local) de `booking_use_case.py` hay una ventana donde el
proceso puede morir DESPUÉS de que Cal.com ya creó la reserva pero ANTES de
que Postgres se entere. Sin reconciliación, esa cita queda `pending_provider`
para siempre aunque Cal.com sí la tenga. `find_booking_by_metadata` (puerto
`BookingProvider`) es la única forma de preguntarle al proveedor "¿llegaste
a crear esto?" sin depender de que el propio proceso recuerde el resultado.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from application.booking_use_case import BookingOutcome, serialize_booking_outcome
from application.ports.booking_provider import BookingProvider
from application.reminder_service import create_reminders_for_appointment
from infrastructure.alerting import send_alert_email
from infrastructure.db.models import Appointment, IdempotencyKey

logger = logging.getLogger("quickcita.reconciliation")

_DEFAULT_STALE_AFTER = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class ReconciliationSummary:
    examined: int
    confirmed: int
    failed: int


async def _stale_pending_appointments(
    session: AsyncSession, *, older_than: timedelta, now: datetime
) -> list[Appointment]:
    cutoff = now - older_than
    result = await session.execute(
        select(Appointment)
        .where(Appointment.status == "pending_provider", Appointment.created_at < cutoff)
        .order_by(Appointment.created_at)
    )
    return list(result.scalars().all())


async def _confirm_from_provider_result(
    session: AsyncSession,
    appointment: Appointment,
    booking_result,  # BookingResult — import evitado para no acoplar el tipo exacto aquí.
) -> None:
    outcome = BookingOutcome(
        appointment_id=appointment.id,
        booking_uid=booking_result.booking_uid,
        status="confirmed",
        starts_at=booking_result.starts_at,
        ends_at=booking_result.ends_at,
    )
    await session.execute(
        Appointment.__table__.update()
        .where(Appointment.id == appointment.id)
        .values(
            status="confirmed",
            cal_com_booking_uid=outcome.booking_uid,
            updated_at=datetime.now(timezone.utc),
        )
    )
    if appointment.idempotency_key is not None:
        await session.execute(
            IdempotencyKey.__table__.update()
            .where(IdempotencyKey.key == appointment.idempotency_key)
            .values(response=serialize_booking_outcome(outcome))
        )
    await session.commit()
    try:
        await create_reminders_for_appointment(
            session,
            appointment_id=appointment.id,
            business_id=appointment.business_id,
            starts_at=appointment.starts_at,
        )
    except Exception as exc:  # noqa: BLE001 — ver comentario abajo.
        # La cita YA quedó `confirmed` arriba (commit ya corrió): un fallo al
        # crear los recordatorios es una conveniencia operativa rota, NUNCA
        # debe hacer que la reconciliación reporte esta cita como no resuelta.
        # Se loguea + alerta (RFC-011) y se sigue de largo, sin relanzar.
        logger.error(
            "create_reminders_failed_after_confirmed",
            extra={"appointment_id": str(appointment.id), "error": str(exc)},
        )
        await asyncio.to_thread(
            send_alert_email,
            subject="Falló la creación de recordatorios tras reconciliar una cita",
            body=(
                f"appointment_id={appointment.id} business_id={appointment.business_id} "
                f"error={exc}"
            ),
        )


async def _mark_failed(session: AsyncSession, appointment: Appointment) -> None:
    await session.execute(
        Appointment.__table__.update()
        .where(Appointment.id == appointment.id)
        .values(status="failed", updated_at=datetime.now(timezone.utc))
    )
    if appointment.idempotency_key is not None:
        await session.execute(
            IdempotencyKey.__table__.delete().where(
                IdempotencyKey.key == appointment.idempotency_key
            )
        )
    await session.commit()
    # `send_alert_email` es síncrona (smtplib, hasta 10s) — correrla directo
    # bloquearía el event loop completo (API+cron+worker comparten proceso).
    await asyncio.to_thread(
        send_alert_email,
        subject="Reconciliación: cita quedó failed (Cal.com nunca la tiene)",
        body=(
            f"appointment_id={appointment.id} business_id={appointment.business_id} "
            f"idempotency_key={appointment.idempotency_key} "
            f"created_at={appointment.created_at.isoformat()}"
        ),
    )


async def reconcile_pending_appointments(
    session_factory: async_sessionmaker[AsyncSession],
    booking_provider: BookingProvider,
    *,
    older_than: timedelta = _DEFAULT_STALE_AFTER,
    now: datetime | None = None,
) -> ReconciliationSummary:
    """Atiende `appointments` en `pending_provider` más viejas que
    `older_than`. Por cada una: pregunta a Cal.com por
    `idempotency_key` vía `find_booking_by_metadata`. Si Cal.com SÍ la
    tiene, confirma localmente (mismo camino de éxito que
    `booking_use_case.py` PASO 3) y crea sus recordatorios; si no,
    marca `failed` y dispara la alerta RFC-011 — nunca deja una cita vieja
    en `pending_provider` sin resolver."""
    now = now or datetime.now(timezone.utc)

    async with session_factory() as session:
        stale = await _stale_pending_appointments(session, older_than=older_than, now=now)

    confirmed = failed = 0
    for appointment in stale:
        if appointment.idempotency_key is None:
            # No debería pasar (PASO 1 siempre inserta con idempotency_key),
            # pero si pasa no hay forma de buscarla en Cal.com por metadata
            # — se trata igual que "Cal.com no la tiene".
            booking_result = None
        else:
            booking_result = await booking_provider.find_booking_by_metadata(
                {"idempotency_key": appointment.idempotency_key}
            )

        async with session_factory() as session:
            # Releer dentro de la sesión que va a escribir, por si el
            # estado cambió entre el SELECT de arriba y aquí (otro worker,
            # o el propio booking_use_case cerrándola justo ahora).
            fresh = await session.get(Appointment, appointment.id)
            if fresh is None or fresh.status != "pending_provider":
                continue

            if booking_result is not None:
                await _confirm_from_provider_result(session, fresh, booking_result)
                confirmed += 1
            else:
                await _mark_failed(session, fresh)
                failed += 1

    return ReconciliationSummary(examined=len(stale), confirmed=confirmed, failed=failed)
