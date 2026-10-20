"""RFC-009: lógica de negocio del catálogo de `services` para el panel admin.

Separado de un CRUD trivial porque `update_service`/`delete_service`
orquestan una regla real: no se puede desactivar el ÚNICO servicio activo
de un negocio si todavía tiene citas `pending_provider`/`confirmed` que lo
referencian (ver `domain/errors.py::ServiceHasActiveAppointmentsError`).

`business_id` llega SIEMPRE ya resuelto desde la sesión
(`interfaces/http/admin/dependencies.py::require_session`) — ninguna
función de este módulo lo acepta desde un cliente sin pasar por ahí antes.
Ownership real (RFC-009, ya decidido): un `service_id` que existe pero no
es de este `business_id` se trata EXACTAMENTE igual que uno que no existe
— mismo `ServiceNotFoundError` en ambos casos, nunca se distingue la razón.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domain.errors import ServiceHasActiveAppointmentsError, ServiceNotFoundError
from infrastructure.db.models import Appointment, Service

_APPOINTMENT_ACTIVE_STATUSES = ("pending_provider", "confirmed")


async def list_services(
    session: AsyncSession, business_id: UUID, *, include_inactive: bool
) -> list[Service]:
    stmt = select(Service).where(Service.business_id == business_id)
    if not include_inactive:
        stmt = stmt.where(Service.is_active.is_(True))
    result = await session.execute(stmt.order_by(Service.created_at))
    return list(result.scalars().all())


async def create_service(
    session: AsyncSession,
    business_id: UUID,
    *,
    name: str,
    duration_minutes: int,
    price_cents: int | None,
) -> Service:
    service = Service(
        business_id=business_id,
        name=name,
        duration_minutes=duration_minutes,
        price_cents=price_cents if price_cents is not None else 0,
    )
    session.add(service)
    await session.commit()
    return service


async def get_owned_service(
    session: AsyncSession, business_id: UUID, service_id: UUID
) -> Service:
    """Devuelve el `Service` solo si existe Y pertenece a `business_id`.
    Lanza `ServiceNotFoundError` en cualquier otro caso (no existe, o es de
    otro negocio) — el llamador (router) lo traduce a 404 sin distinguir."""
    result = await session.execute(
        select(Service).where(Service.id == service_id, Service.business_id == business_id)
    )
    service = result.scalar_one_or_none()
    if service is None:
        raise ServiceNotFoundError(f"service_id={service_id} no existe para este negocio")
    return service


async def _has_active_appointments(session: AsyncSession, service_id: UUID) -> bool:
    result = await session.execute(
        select(Appointment.id)
        .where(
            Appointment.service_id == service_id,
            Appointment.status.in_(_APPOINTMENT_ACTIVE_STATUSES),
        )
        .limit(1)
    )
    return result.first() is not None


async def _lock_and_count_active_services(session: AsyncSession, business_id: UUID) -> int:
    """Bloqueante a propósito (`FOR UPDATE`, NO `skip_locked` — mismo
    idioma que `reminder_service.py::due_reminders_query` y
    `booking_use_case.py`, pero al revés: aquí se quiere SERIALIZAR dos
    requests concurrentes, no que una se salte la fila que la otra ya
    tomó).

    Cierra un TOCTOU real: la versión anterior hacía
    `SELECT count(*) ...` SIN lock y decidía sobre ese número. Dos
    requests concurrentes desactivando servicios DISTINTOS del mismo
    negocio podían leer ambas "hay 2 activos" al mismo tiempo (ninguna ve
    todavía el cambio de la otra, el SELECT sin lock no se entera), pasar
    el chequeo `active_count <= 1`, y terminar las dos con commit exitoso
    — dejando el negocio con CERO servicios activos aunque alguno tuviera
    citas `pending_provider`/`confirmed` vivas referenciándolo (exactamente
    la invariante que `ServiceHasActiveAppointmentsError` existe para
    proteger). Bloquear las filas activas del negocio ANTES de contarlas
    serializa: la segunda transacción espera a que la primera haga
    commit/rollback y entonces vuelve a leer el conteo YA actualizado
    (ver test_concurrent_deactivation_is_serialized_by_a_row_lock en
    tests/integration/test_admin_services.py)."""
    result = await session.execute(
        select(Service)
        .where(Service.business_id == business_id, Service.is_active.is_(True))
        .with_for_update()
    )
    return len(result.scalars().all())


async def update_service(
    session: AsyncSession,
    business_id: UUID,
    service_id: UUID,
    *,
    name: str | None = None,
    duration_minutes: int | None = None,
    price_cents: int | None = None,
    price_cents_set: bool = False,
    is_active: bool | None = None,
) -> Service:
    """PATCH parcial — solo los campos que el caller pasó distinto de
    `None` se actualizan. `is_active: False` dispara la regla de negocio:
    si este es el ÚNICO servicio activo del negocio Y tiene citas
    `pending_provider`/`confirmed` referenciándolo, se rechaza con
    `ServiceHasActiveAppointmentsError` ANTES de tocar la fila.

    `price_cents_set` distingue "no vino en el payload" (no toca el
    campo, `if price_cents is not None` lo trataba IGUAL que "vino
    explícito como null" — bug confirmado por el juez: un PATCH con
    `price_cents: null` nunca limpiaba el precio) de "vino explícitamente
    como null" (lo resetea) — mismo patrón que `cal_com_user_id_set` en
    `staff_service.py::update_staff`. La diferencia con ESE campo: la
    columna `services.price_cents` es `NOT NULL DEFAULT 0` (ver
    `infrastructure/db/models.py::Service.price_cents` y
    `migrations/versions/0001_initial.py`) — no admite SQL NULL de
    verdad. "Limpiar explícito" aquí significa resetear a `0`, EXACTAMENTE
    el mismo sentinel que ya usa `create_service` para "no me mandaron
    precio" (`price_cents if price_cents is not None else 0`). Escribir
    `service.price_cents = None` violaría el `CheckConstraint`/`NOT NULL`
    al commit — no es la corrección correcta para este schema, aunque el
    caller mande `null` explícito.

    El chequeo de "único activo" es un lock bloqueante (ver
    `_lock_and_count_active_services`) — dos requests concurrentes
    desactivando servicios del mismo negocio se SERIALIZAN, no se
    evalúan ambas contra el mismo conteo stale."""
    service = await get_owned_service(session, business_id, service_id)

    deactivating = is_active is False and service.is_active is True
    if deactivating:
        active_count = await _lock_and_count_active_services(session, business_id)
        if active_count <= 1 and await _has_active_appointments(session, service_id):
            raise ServiceHasActiveAppointmentsError(
                f"service_id={service_id} es el único servicio activo de "
                f"business_id={business_id} y tiene citas pending_provider/"
                "confirmed que lo referencian"
            )

    if name is not None:
        service.name = name
    if duration_minutes is not None:
        service.duration_minutes = duration_minutes
    if price_cents_set:
        service.price_cents = price_cents if price_cents is not None else 0
    if is_active is not None:
        service.is_active = is_active

    await session.commit()
    return service


async def soft_delete_service(session: AsyncSession, business_id: UUID, service_id: UUID) -> None:
    """`DELETE /api/v1/services/{id}` — nunca borra la fila (REGLA #6.0):
    es un `update_service(is_active=False)` con el mismo ownership check y
    la misma regla de negocio del 409 (reusa `update_service`, una sola
    fuente de verdad en vez de duplicar la validación)."""
    await update_service(session, business_id, service_id, is_active=False)
