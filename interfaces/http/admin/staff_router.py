"""RFC-009: profesionales del panel admin.

`GET/POST /api/v1/staff`, `PATCH /api/v1/staff/{id}`,
`GET/PUT /api/v1/staff/{id}/services` — router delgado, toda la lógica
(ownership, reemplazo de `staff_services`) vive en
`application/staff_service.py`.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from application import staff_service as staff_app
from domain.errors import (
    ServiceNotFoundError,
    StaffHasActiveAppointmentsError,
    StaffNotFoundError,
)
from interfaces.http.admin.dependencies import require_session
from interfaces.http.admin.schemas import ServiceResponse, StaffResponse
from interfaces.http.dependencies import get_session

router = APIRouter(prefix="/api/v1/staff", tags=["admin-staff"])


class CreateStaffRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    cal_com_user_id: str | None = Field(default=None, max_length=200)


class UpdateStaffRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    cal_com_user_id: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None


class ReplaceStaffServicesRequest(BaseModel):
    service_ids: list[UUID] = Field(default_factory=list)


@router.get("", response_model=list[StaffResponse])
async def list_staff(
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> list[StaffResponse]:
    staff = await staff_app.list_staff(session, business_id)
    return [StaffResponse.model_validate(s) for s in staff]


@router.post("", response_model=StaffResponse, status_code=201)
async def create_staff(
    payload: CreateStaffRequest,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> StaffResponse:
    staff = await staff_app.create_staff(
        session,
        business_id,
        full_name=payload.full_name,
        cal_com_user_id=payload.cal_com_user_id,
    )
    return StaffResponse.model_validate(staff)


@router.patch("/{staff_id}", response_model=StaffResponse)
async def update_staff(
    staff_id: UUID,
    payload: UpdateStaffRequest,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> StaffResponse:
    try:
        staff = await staff_app.update_staff(
            session,
            business_id,
            staff_id,
            full_name=payload.full_name,
            cal_com_user_id=payload.cal_com_user_id,
            # Distingue "cal_com_user_id no vino en el payload" (no toca el
            # campo) de "vino explícitamente como null" (lo limpia) — ver
            # docstring de application/staff_service.py::update_staff.
            cal_com_user_id_set="cal_com_user_id" in payload.model_fields_set,
            is_active=payload.is_active,
        )
    except StaffNotFoundError:
        raise HTTPException(status_code=404, detail="not_found") from None
    except StaffHasActiveAppointmentsError:
        raise HTTPException(
            status_code=409, detail="staff_has_active_appointments"
        ) from None
    return StaffResponse.model_validate(staff)


@router.get("/{staff_id}/services", response_model=list[ServiceResponse])
async def list_staff_services(
    staff_id: UUID,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> list[ServiceResponse]:
    try:
        services = await staff_app.list_staff_service_ids(session, business_id, staff_id)
    except StaffNotFoundError:
        raise HTTPException(status_code=404, detail="not_found") from None
    return [ServiceResponse.model_validate(s) for s in services]


@router.put("/{staff_id}/services", response_model=list[ServiceResponse])
async def replace_staff_services(
    staff_id: UUID,
    payload: ReplaceStaffServicesRequest,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> list[ServiceResponse]:
    try:
        services = await staff_app.replace_staff_services(
            session, business_id, staff_id, payload.service_ids
        )
    except StaffNotFoundError:
        raise HTTPException(status_code=404, detail="not_found") from None
    except ServiceNotFoundError:
        # Alguno de los service_ids no existe/no es de este negocio —
        # mismo 404 genérico (ownership transitivo, ver docstring de
        # application/staff_service.py::replace_staff_services).
        raise HTTPException(status_code=404, detail="not_found") from None
    return [ServiceResponse.model_validate(s) for s in services]
