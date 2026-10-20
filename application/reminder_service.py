"""RFC-008a: ciclo de vida de `reminder_log` — creación al confirmar una
cita, selección de los que están debidos, envío (vía `MessagingProvider`,
hoy el stub de RFC-006) y política de reintentos.

`booking_use_case.py` llama a `create_reminders_for_appointment` justo
después de que el PASO 3 (cierre atómico) confirma una cita — no antes,
para no crear recordatorios de una cita que terminó fallando.

El WORKER que invoca `send_due_reminders` en un loop periódico (RFC-008b)
NO se implementa aquí todavía — ver `application/reconciliation_service.py`
para la misma salvedad sobre el cron de reconciliación. Esto solo deja la
lógica lista para que ese scheduler la llame.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import Select, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.ports.messaging_provider import MessagingProvider
from infrastructure.db.models import Appointment, Customer, ReminderLog, Service

logger = logging.getLogger("quickcita.reminders")

# Política de reintento B (ya diseñada, decisión cerrada): 4 reintentos con
# estos delays en minutos, indexados por `attempt_count - 1` tras la
# PRIMERA falla (attempt_count pasa de 0 a 1 en la primera falla); al
# quinto intento fallido (attempt_count == MAX_REMINDER_ATTEMPTS) se marca
# failed_permanent — no hay un quinto delay porque no hay un sexto intento.
REMINDER_RETRY_DELAYS_MINUTES: tuple[int, ...] = (5, 20, 80, 240)
MAX_REMINDER_ATTEMPTS = 5

_REMINDER_OFFSETS: tuple[timedelta, timedelta] = (timedelta(hours=24), timedelta(hours=2))


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------- #
# Creación (llamada por booking_use_case tras confirmar la cita)
# --------------------------------------------------------------------- #


async def create_reminders_for_appointment(
    session: AsyncSession,
    *,
    appointment_id: UUID,
    business_id: UUID,
    starts_at: datetime,
    now: datetime | None = None,
) -> list[UUID]:
    """Crea las filas h24/h2 en `reminder_log` para una cita recién
    confirmada. Si `starts_at - offset` ya quedó en el pasado (la cita se
    agendó con menos de 24h/2h de anticipación), esa fila NO se crea —
    mandar un recordatorio "24h antes" cuando ya solo faltan 3 horas sería
    información falsa, no solo tardía. No forma parte de una transacción
    más amplia a propósito: si esto falla, la cita ya quedó `confirmed`
    (PASO 3 de `booking_use_case.py` ya cerró su propia transacción antes
    de llamar aquí) — un recordatorio es una conveniencia, no debe poder
    tumbar la confirmación de la cita.
    """
    now = now or _utcnow()
    created_ids: list[UUID] = []
    for offset in _REMINDER_OFFSETS:
        scheduled_for = starts_at - offset
        if scheduled_for <= now:
            continue
        reminder = ReminderLog(
            appointment_id=appointment_id,
            business_id=business_id,
            scheduled_for=scheduled_for,
        )
        session.add(reminder)
        await session.flush()
        created_ids.append(reminder.id)
    await session.commit()
    return created_ids


# --------------------------------------------------------------------- #
# Selección de recordatorios debidos — función PURA de query (solo
# construye el Select; ejecutarlo con FOR UPDATE SKIP LOCKED es trabajo de
# `claim_due_reminders`, la parte impura).
# --------------------------------------------------------------------- #


def due_reminders_query(now: datetime, *, batch_size: int = 50) -> Select:
    """`pending` vencidos OR `retrying` cuyo `next_retry_at` ya venció —
    exactamente la rama ya diseñada. Pura: no toca la sesión, no ejecuta
    nada, solo construye el `Select`."""
    return (
        select(ReminderLog)
        .where(
            ((ReminderLog.status == "pending") & (ReminderLog.scheduled_for <= now))
            | ((ReminderLog.status == "retrying") & (ReminderLog.next_retry_at <= now))
        )
        .order_by(ReminderLog.scheduled_for)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )


async def claim_due_reminders(
    session: AsyncSession, now: datetime, *, batch_size: int = 50
) -> list[ReminderLog]:
    """Ejecuta `due_reminders_query` con `FOR UPDATE SKIP LOCKED` (así que
    dos workers corriendo a la vez nunca reclaman la misma fila) y las
    marca `sending` en la MISMA transacción, antes de soltar el lock —
    evita que una caída entre "leer" y "marcar" deje la fila disponible
    para que otro worker la reclame también."""
    result = await session.execute(due_reminders_query(now, batch_size=batch_size))
    rows = list(result.scalars().all())
    for row in rows:
        row.status = "sending"
    await session.commit()
    return rows


# --------------------------------------------------------------------- #
# Política de reintentos — función PURA (no toca la sesión).
# --------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class ReminderRetryOutcome:
    status: str  # 'retrying' | 'failed_permanent'
    attempt_count: int
    next_retry_at: datetime | None


def compute_retry_outcome(
    *, attempt_count_before: int, now: datetime, appointment_starts_at: datetime
) -> ReminderRetryOutcome:
    """Decide qué pasa tras UNA falla de envío. `appointment_starts_at` ya
    pasado fuerza `failed_permanent` incondicionalmente (seguir
    reintentando un recordatorio de una cita que ya ocurrió no tiene
    sentido), independientemente de cuántos intentos quedaban."""
    attempt_count = attempt_count_before + 1

    if appointment_starts_at <= now:
        return ReminderRetryOutcome(
            status="failed_permanent", attempt_count=attempt_count, next_retry_at=None
        )

    if attempt_count >= MAX_REMINDER_ATTEMPTS:
        return ReminderRetryOutcome(
            status="failed_permanent", attempt_count=attempt_count, next_retry_at=None
        )

    delay_minutes = REMINDER_RETRY_DELAYS_MINUTES[attempt_count - 1]
    next_retry_at = now + timedelta(minutes=delay_minutes)
    return ReminderRetryOutcome(
        status="retrying", attempt_count=attempt_count, next_retry_at=next_retry_at
    )


# --------------------------------------------------------------------- #
# Envío — impuro, usa el MessagingProvider inyectado (hoy: el stub).
# --------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class ReminderRunSummary:
    sent: int
    retrying: int
    failed_permanent: int
    skipped_cancelled: int


async def _load_reminder_message_data(
    session: AsyncSession, reminder: ReminderLog
) -> tuple[str, str, datetime] | None:
    """Devuelve `(whatsapp_phone, service_name, starts_at)` para construir
    el texto del recordatorio, o `None` si la cita ya no existe/no está
    confirmada (en cuyo paso el caller debe tratarlo como
    `skipped_cancelled`, no como una falla de envío)."""
    row = await session.execute(
        select(Customer.whatsapp_phone, Service.name, Appointment.starts_at, Appointment.status)
        .select_from(Appointment)
        .join(Customer, Customer.id == Appointment.customer_id)
        .join(Service, Service.id == Appointment.service_id)
        .where(Appointment.id == reminder.appointment_id)
    )
    record = row.first()
    if record is None or record.status != "confirmed":
        return None
    return record[0], record[1], record[2]


async def send_due_reminders(
    session: AsyncSession,
    messaging_provider: MessagingProvider,
    *,
    now: datetime | None = None,
    batch_size: int = 50,
) -> ReminderRunSummary:
    """Reclama y procesa un lote de recordatorios debidos. Cada fila se
    cierra en su PROPIA transacción corta (vía `session.commit()` por
    fila) para que un fallo al enviar la fila N no deje sin cerrar las
    N-1 que sí se enviaron bien."""
    now = now or _utcnow()
    claimed = await claim_due_reminders(session, now, batch_size=batch_size)

    sent = retrying = failed_permanent = skipped_cancelled = 0

    for reminder in claimed:
        message_data = await _load_reminder_message_data(session, reminder)
        if message_data is None:
            reminder.status = "skipped_cancelled"
            await session.commit()
            skipped_cancelled += 1
            continue

        phone, service_name, starts_at = message_data
        try:
            await messaging_provider.send_template(
                phone,
                "recordatorio_cita",
                {"service_name": service_name, "starts_at": starts_at.isoformat()},
            )
        except Exception as exc:  # noqa: BLE001 — cualquier falla del proveedor es "no se pudo enviar".
            outcome = compute_retry_outcome(
                attempt_count_before=reminder.attempt_count,
                now=now,
                appointment_starts_at=starts_at,
            )
            reminder.status = outcome.status
            reminder.attempt_count = outcome.attempt_count
            reminder.next_retry_at = outcome.next_retry_at
            reminder.last_error = str(exc)[:500]
            await session.commit()
            if outcome.status == "failed_permanent":
                failed_permanent += 1
                logger.error(
                    "reminder_failed_permanent",
                    extra={"reminder_id": str(reminder.id), "error": str(exc)},
                )
            else:
                retrying += 1
            continue

        reminder.status = "sent"
        reminder.sent_at = now
        await session.commit()
        sent += 1

    return ReminderRunSummary(
        sent=sent,
        retrying=retrying,
        failed_permanent=failed_permanent,
        skipped_cancelled=skipped_cancelled,
    )


async def skip_pending_reminders_for_appointment(
    session: AsyncSession, appointment_id: UUID
) -> int:
    """Usado por `cancellation_use_case.py`: marca `skipped_cancelled`
    cualquier recordatorio todavía `pending`/`retrying` de una cita que se
    acaba de cancelar. Devuelve cuántas filas se actualizaron."""
    result = await session.execute(
        update(ReminderLog)
        .where(
            ReminderLog.appointment_id == appointment_id,
            ReminderLog.status.in_(("pending", "retrying")),
        )
        .values(status="skipped_cancelled")
    )
    return result.rowcount or 0
