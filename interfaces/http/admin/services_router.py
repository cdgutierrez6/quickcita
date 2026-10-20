"""RFC-009: catálogo de servicios del panel admin.

`GET/POST /api/v1/services`, `PATCH/DELETE /api/v1/services/{id}` — router
delgado, toda la lógica de negocio (ownership, soft-delete, el 409 de
"único servicio activo con citas") vive en
`application/services_catalog_service.py`.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from application import services_catalog_service as catalog
from domain.errors import ServiceHasActiveAppointmentsError, ServiceNotFoundError
from interfaces.http.admin.dependencies import require_session
from interfaces.http.admin.schemas import ServiceResponse
from interfaces.http.dependencies import get_session

router = APIRouter(prefix="/api/v1/services", tags=["admin-services"])


class CreateServiceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    duration_minutes: int = Field(gt=0)
    price_cents: int | None = Field(default=None, ge=0)


class UpdateServiceRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    duration_minutes: int | None = Field(default=None, gt=0)
    price_cents: int | None = Field(default=None, ge=0)
    is_active: bool | None = None


@router.get("", response_model=list[ServiceResponse])
async def list_services(
    include_inactive: bool = False,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> list[ServiceResponse]:
    services = await catalog.list_services(
        session, business_id, include_inactive=include_inactive
    )
    return [ServiceResponse.model_validate(s) for s in services]


@router.post("", response_model=ServiceResponse, status_code=201)
async def create_service(
    payload: CreateServiceRequest,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> ServiceResponse:
    service = await catalog.create_service(
        session,
        business_id,
        name=payload.name,
        duration_minutes=payload.duration_minutes,
        price_cents=payload.price_cents,
    )
    return ServiceResponse.model_validate(service)


@router.patch("/{service_id}", response_model=ServiceResponse)
async def update_service(
    service_id: UUID,
    payload: UpdateServiceRequest,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> ServiceResponse:
    try:
        service = await catalog.update_service(
            session,
            business_id,
            service_id,
            name=payload.name,
            duration_minutes=payload.duration_minutes,
            price_cents=payload.price_cents,
            # Distingue "price_cents no vino en el payload" (no toca el
            # campo) de "vino explícitamente como null" (lo resetea a 0 —
            # ver docstring de
            # application/services_catalog_service.py::update_service para
            # por qué 0 y no NULL real) — mismo patrón que
            # cal_com_user_id_set en staff_router.py.
            price_cents_set="price_cents" in payload.model_fields_set,
            is_active=payload.is_active,
        )
    except ServiceNotFoundError:
        # 404 único: no se distingue "no existe" de "no es tuyo" (ownership
        # real, ya decidido).
        raise HTTPException(status_code=404, detail="not_found") from None
    except ServiceHasActiveAppointmentsError:
        raise HTTPException(
            status_code=409, detail="service_has_active_appointments"
        ) from None
    return ServiceResponse.model_validate(service)


@router.delete("/{service_id}", status_code=204)
async def delete_service(
    service_id: UUID,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> None:
    try:
        await catalog.soft_delete_service(session, business_id, service_id)
    except ServiceNotFoundError:
        raise HTTPException(status_code=404, detail="not_found") from None
    except ServiceHasActiveAppointmentsError:
        raise HTTPException(
            status_code=409, detail="service_has_active_appointments"
        ) from None
