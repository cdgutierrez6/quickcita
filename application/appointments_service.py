"""RFC-009: listado de solo lectura de `appointments` para el panel admin
— el panel NO reemplaza a Cal.com (ya decidido: sin crear/editar citas
aquí, eso sigue siendo responsabilidad de Cal.com vía
`application/booking_use_case.py`/webhooks).

Paginación por CURSOR (keyset), no OFFSET — mismo principio que
`application/reminder_service.py::due_reminders_query` (función pura que
solo construye el `Select`, la ejecución/side-effects viven aparte):
`build_appointments_query` es pura y testeable sin DB; `list_appointments`
es la parte impura que la ejecuta.

El cursor es opaco para el cliente (base64 de `"{starts_at_iso}|{id}"`) —
nunca se expone la codificación interna como contrato; si el esquema de
ordenamiento cambiara, solo este módulo necesita cambiar.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.db.models import Appointment

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


class InvalidCursorError(ValueError):
    """El cursor recibido no tiene el formato que `encode_cursor` produce.
    Se traduce a HTTP 400 en el router — es un error de INPUT del cliente,
    no una excepción de dominio (nunca representó una regla de negocio)."""


def encode_cursor(starts_at: datetime, appointment_id: UUID) -> str:
    raw = f"{starts_at.isoformat()}|{appointment_id}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        starts_at_raw, id_raw = raw.rsplit("|", 1)
        return datetime.fromisoformat(starts_at_raw), UUID(id_raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidCursorError(f"cursor inválido: {cursor!r}") from exc


@dataclass(frozen=True, slots=True)
class AppointmentPage:
    items: list[Appointment]
    next_cursor: str | None


def build_appointments_query(
    business_id: UUID,
    *,
    date_from: datetime | None,
    date_to: datetime | None,
    status: str | None,
    cursor_after: tuple[datetime, UUID] | None,
    limit: int,
) -> Select:
    """Pura: construye el `Select` ordenado por `(starts_at, id)` ascendente
    (keyset estable — dos citas nunca comparten `(starts_at, id)`, así que
    el orden es determinista incluso con `starts_at` repetidos). Pide
    `limit + 1` filas para que el caller sepa si hay una página siguiente
    sin una query de `COUNT` aparte."""
    stmt = select(Appointment).where(Appointment.business_id == business_id)
    if date_from is not None:
        stmt = stmt.where(Appointment.starts_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(Appointment.starts_at <= date_to)
    if status is not None:
        stmt = stmt.where(Appointment.status == status)
    if cursor_after is not None:
        cursor_starts_at, cursor_id = cursor_after
        stmt = stmt.where(
            tuple_(Appointment.starts_at, Appointment.id) > (cursor_starts_at, cursor_id)
        )
    return stmt.order_by(Appointment.starts_at, Appointment.id).limit(limit + 1)


async def list_appointments(
    session: AsyncSession,
    business_id: UUID,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
) -> AppointmentPage:
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    cursor_after = decode_cursor(cursor) if cursor else None

    stmt = build_appointments_query(
        business_id,
        date_from=date_from,
        date_to=date_to,
        status=status,
        cursor_after=cursor_after,
        limit=limit,
    )
    result = await session.execute(stmt)
    rows = list(result.scalars().all())

    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = encode_cursor(items[-1].starts_at, items[-1].id) if has_more and items else None
    return AppointmentPage(items=items, next_cursor=next_cursor)
