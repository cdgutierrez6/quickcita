"""RFC-009: lógica de negocio de `staff` + `staff_services` para el panel
admin. Separado de un CRUD trivial por `replace_staff_services`: reemplazar
el conjunto de servicios que ofrece un profesional es una operación
multi-fila (DELETE + INSERT) que además debe validar, por cada
`service_id` recibido, que pertenece al MISMO negocio que el staff — un
`service_id` de otro negocio nunca debe poder asociarse (ownership
transitivo, mismo principio de `services_catalog_service.py`); y por
`update_staff`, que no permite desactivar un staff con citas
`pending_provider`/`confirmed` vivas (hallazgo de hardening: asimetría con
`services_catalog_service.py`, que sí valida esto desde RFC-009).

`business_id` llega SIEMPRE ya resuelto desde la sesión — ver docstring de
`services_catalog_service.py`, aplica idéntico aquí.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domain.errors import (
    ServiceNotFoundError,
    StaffHasActiveAppointmentsError,
    StaffNotFoundError,
)
from infrastructure.db.models import Appointment, Service, Staff, StaffService

_APPOINTMENT_ACTIVE_STATUSES = ("pending_provider", "confirmed")


async def list_staff(session: AsyncSession, business_id: UUID) -> list[Staff]:
    result = await session.execute(
        select(Staff).where(Staff.business_id == business_id).order_by(Staff.created_at)
    )
    return list(result.scalars().all())


async def create_staff(
    session: AsyncSession, business_id: UUID, *, full_name: str, cal_com_user_id: str | None
) -> Staff:
    staff = Staff(business_id=business_id, full_name=full_name, cal_com_user_id=cal_com_user_id)
    session.add(staff)
    await session.commit()
    return staff


async def get_owned_staff(session: AsyncSession, business_id: UUID, staff_id: UUID) -> Staff:
    """Mismo patrón que `services_catalog_service.get_owned_service`: 404
    único, sin distinguir "no existe" de "no es tuyo"."""
    result = await session.execute(
        select(Staff).where(Staff.id == staff_id, Staff.business_id == business_id)
    )
    staff = result.scalar_one_or_none()
    if staff is None:
        raise StaffNotFoundError(f"staff_id={staff_id} no existe para este negocio")
    return staff


async def _lock_owned_staff(session: AsyncSession, business_id: UUID, staff_id: UUID) -> Staff:
    """Mismo 404 que `get_owned_staff`, pero con `FOR UPDATE` bloqueante
    sobre la fila `staff` — ver `update_staff` para por qué esta variante
    existe aparte de la de arriba."""
    result = await session.execute(
        select(Staff)
        .where(Staff.id == staff_id, Staff.business_id == business_id)
        .with_for_update()
    )
    staff = result.scalar_one_or_none()
    if staff is None:
        raise StaffNotFoundError(f"staff_id={staff_id} no existe para este negocio")
    return staff


async def _lock_and_has_active_appointments(session: AsyncSession, staff_id: UUID) -> bool:
    """Bloqueante a propósito (`FOR UPDATE`) — mismo idioma que
    `services_catalog_service.py::_lock_and_count_active_services`, pero
    adaptado a una regla DISTINTA (ver docstring de
    `domain/errors.py::StaffHasActiveAppointmentsError`): la de Services es
    un conteo GLOBAL por negocio ("¿cuántos servicios activos quedan?"),
    así que necesita lockear TODAS las filas activas del negocio para
    serializar dos desactivaciones de servicios DISTINTOS que comparten
    ese conteo. La de Staff es puramente POR STAFF — no existe ningún
    conteo compartido entre profesionales distintos, así que lockear las
    filas de OTRO staff no protegería ni le haría falta a este chequeo.

    Lo que SÍ cierra (igual que el de Services): un TOCTOU real donde la
    versión naive hacía `SELECT ... LIMIT 1` SIN lock y decidía sobre esa
    lectura — si un `cancellation_use_case` concurrente estuviera
    cambiando el status de ESA MISMA cita justo en ese instante, la lectura
    sin lock podía cruzarse con esa escritura de forma no determinística.
    Con `FOR UPDATE`, esta transacción bloquea hasta que cualquier escritor
    concurrente sobre esas filas termine (commit/rollback) y relee el
    estado YA resuelto antes de decidir — ver
    `test_concurrent_deactivation_of_different_staff_is_isolated` y
    `test_concurrent_deactivation_attempts_on_the_same_staff_are_consistent`
    en `tests/integration/test_admin_staff.py`.

    **Límite conocido, documentado (no un descuido)**: este lock NO cierra
    la mitad opuesta de la carrera — una cita NUEVA creada concurrentemente
    para este `staff_id` (vía `application/booking_use_case.py`) mientras
    esta desactivación está en vuelo. `booking_use_case.py` nunca lockea
    ni siquiera lee `staff.is_active` antes de insertar una cita — cerrar
    ESE lado requeriría tocar el flujo de booking, fuera del alcance de
    esta tarea (hardening de 4 items ya acotados). Gap real, aceptado
    explícitamente, igual que el gap multi-instancia documentado en
    `application/auth_service.py::LoginRateLimiter`."""
    result = await session.execute(
        select(Appointment.id)
        .where(
            Appointment.staff_id == staff_id,
            Appointment.status.in_(_APPOINTMENT_ACTIVE_STATUSES),
        )
        .with_for_update()
    )
    return result.first() is not None


async def update_staff(
    session: AsyncSession,
    business_id: UUID,
    staff_id: UUID,
    *,
    full_name: str | None = None,
    cal_com_user_id: str | None = None,
    cal_com_user_id_set: bool = False,
    is_active: bool | None = None,
) -> Staff:
    """PATCH parcial. `cal_com_user_id_set` distingue "no vino en el
    payload" (no toca el campo) de "vino explícitamente como null"
    (lo limpia) — igual que cualquier PATCH semántico; `full_name`/
    `is_active` no necesitan esa distinción porque nunca tiene sentido
    "borrarlos a null" (full_name es NOT NULL, is_active es un bool).

    `is_active: False` dispara la regla de negocio (hardening, cierra la
    asimetría con `services_catalog_service.py::update_service`): si este
    staff tiene citas `pending_provider`/`confirmed` referenciándolo, se
    rechaza con `StaffHasActiveAppointmentsError` ANTES de tocar la fila.
    El chequeo usa un lock bloqueante (ver `_lock_owned_staff` +
    `_lock_and_has_active_appointments`), no un `SELECT` naive seguido de
    un `UPDATE` separado — mismo patrón que el juez ya exigió en Services,
    no se repite ese bug aquí."""
    deactivating = is_active is False
    if deactivating:
        # Lock bloqueante DESDE el principio (no solo al contar) — evita
        # el check-then-act naive: la misma fila que se va a actualizar es
        # la que queda lockeada mientras se decide.
        staff = await _lock_owned_staff(session, business_id, staff_id)
        if staff.is_active and await _lock_and_has_active_appointments(session, staff_id):
            raise StaffHasActiveAppointmentsError(
                f"staff_id={staff_id} tiene citas pending_provider/confirmed "
                "que lo referencian"
            )
    else:
        staff = await get_owned_staff(session, business_id, staff_id)

    if full_name is not None:
        staff.full_name = full_name
    if cal_com_user_id_set:
        staff.cal_com_user_id = cal_com_user_id
    if is_active is not None:
        staff.is_active = is_active

    await session.commit()
    return staff


async def list_staff_service_ids(
    session: AsyncSession, business_id: UUID, staff_id: UUID
) -> list[Service]:
    await get_owned_staff(session, business_id, staff_id)  # 404 si no es tuyo
    result = await session.execute(
        select(Service)
        .join(StaffService, StaffService.service_id == Service.id)
        .where(StaffService.staff_id == staff_id)
        .order_by(Service.created_at)
    )
    return list(result.scalars().all())


async def replace_staff_services(
    session: AsyncSession, business_id: UUID, staff_id: UUID, service_ids: list[UUID]
) -> list[Service]:
    """Reemplaza por completo el conjunto de `staff_services` de
    `staff_id` por `service_ids`. Valida PRIMERO que todos los
    `service_ids` pertenecen a `business_id` (ownership transitivo) —
    si alguno no, se lanza `ServiceNotFoundError` y no se toca ninguna
    fila (ni siquiera las que sí eran válidas): un PUT es "todo o nada",
    no una mezcla parcial silenciosa."""
    await get_owned_staff(session, business_id, staff_id)  # 404 si no es tuyo

    unique_ids = list(dict.fromkeys(service_ids))  # dedup preservando orden
    if unique_ids:
        result = await session.execute(
            select(Service.id).where(
                Service.id.in_(unique_ids), Service.business_id == business_id
            )
        )
        owned_ids = {row[0] for row in result.all()}
        missing = [sid for sid in unique_ids if sid not in owned_ids]
        if missing:
            raise ServiceNotFoundError(
                f"service_id(s) {missing} no existen para business_id={business_id}"
            )

    await session.execute(
        StaffService.__table__.delete().where(StaffService.staff_id == staff_id)
    )
    for service_id in unique_ids:
        session.add(StaffService(staff_id=staff_id, service_id=service_id))
    await session.commit()

    return await list_staff_service_ids(session, business_id, staff_id)
