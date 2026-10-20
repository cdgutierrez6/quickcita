"""RFC-009: lógica de negocio de `staff` + `staff_services` para el panel
admin. Separado de un CRUD trivial por `replace_staff_services`: reemplazar
el conjunto de servicios que ofrece un profesional es una operación
multi-fila (DELETE + INSERT) que además debe validar, por cada
`service_id` recibido, que pertenece al MISMO negocio que el staff — un
`service_id` de otro negocio nunca debe poder asociarse (ownership
transitivo, mismo principio de `services_catalog_service.py`).

`business_id` llega SIEMPRE ya resuelto desde la sesión — ver docstring de
`services_catalog_service.py`, aplica idéntico aquí.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domain.errors import ServiceNotFoundError, StaffNotFoundError
from infrastructure.db.models import Service, Staff, StaffService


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
    "borrarlos a null" (full_name es NOT NULL, is_active es un bool)."""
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
