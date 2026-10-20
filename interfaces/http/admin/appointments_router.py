"""RFC-009: `GET /api/v1/appointments` — SOLO LECTURA (el panel no
reemplaza a Cal.com, ya decidido), paginación por cursor (no OFFSET),
ownership por `business_id` de la sesión.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from application.appointments_service import (
    MAX_PAGE_SIZE,
    InvalidCursorError,
    list_appointments,
)
from interfaces.http.admin.dependencies import require_session
from interfaces.http.admin.schemas import AppointmentResponse
from interfaces.http.dependencies import get_session

router = APIRouter(prefix="/api/v1/appointments", tags=["admin-appointments"])

# Mismo set que domain/errors.py no define como enum, pero
# infrastructure/db/models.py::Appointment sí fija en el CHECK constraint
# `appointments_status_check` — validar aquí evita una query con un status
# imposible que de todos modos devolvería 0 filas sin avisar al cliente
# que escribió mal el filtro.
_VALID_STATUSES = (
    "pending_provider",
    "confirmed",
    "cancelled",
    "completed",
    "no_show",
    "failed",
)


class AppointmentListResponse(BaseModel):
    items: list[AppointmentResponse]
    next_cursor: str | None


@router.get("", response_model=AppointmentListResponse)
async def list_appointments_endpoint(
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = Query(default=None),
    status: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, gt=0, le=MAX_PAGE_SIZE),
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> AppointmentListResponse:
    if status is not None and status not in _VALID_STATUSES:
        raise HTTPException(status_code=422, detail="invalid_status")

    try:
        page = await list_appointments(
            session,
            business_id,
            date_from=from_,
            date_to=to,
            status=status,
            cursor=cursor,
            limit=limit,
        )
    except InvalidCursorError:
        raise HTTPException(status_code=400, detail="invalid_cursor") from None

    return AppointmentListResponse(
        items=[AppointmentResponse.model_validate(a) for a in page.items],
        next_cursor=page.next_cursor,
    )
