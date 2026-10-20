"""RFC-009: `GET/PATCH /api/v1/reminders/settings` — preferencia de envío
de recordatorios 24h/2h del `business_profile` de la sesión.

Deliberadamente SIN un módulo en `application/`: leer/escribir 2 columnas
booleanas del mismo `business_profile` que `require_session` ya resolvió
es un CRUD trivial de verdad (a diferencia de `services`/`staff`, que
tienen reglas de negocio reales) — crear una capa de orquestación para
esto sería sobre-ingeniería (REGLA #2: "no sobre-ingenieries un CRUD
trivial").

Nota: estos flags NO frenan todavía el envío real en
`application/reminder_service.py` — ver el comentario en
`infrastructure/db/models.py::BusinessProfile.reminders_24h_enabled`.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.db.models import BusinessProfile
from interfaces.http.admin.dependencies import require_session
from interfaces.http.dependencies import get_session

router = APIRouter(prefix="/api/v1/reminders", tags=["admin-reminders"])


class ReminderSettingsResponse(BaseModel):
    reminders_24h_enabled: bool
    reminders_2h_enabled: bool


class UpdateReminderSettingsRequest(BaseModel):
    reminders_24h_enabled: bool | None = None
    reminders_2h_enabled: bool | None = None


async def _get_business_or_401(session: AsyncSession, business_id: UUID) -> BusinessProfile:
    business = await session.get(BusinessProfile, business_id)
    if business is None:
        # No debería pasar: require_session ya resolvió este business_id
        # desde una sesión viva respaldada por una FK RESTRICT hacia
        # business_profile. Tratarlo como no-autorizado es más seguro que
        # un 500 sin contexto si alguna vez ocurriera.
        raise HTTPException(status_code=401, detail="unauthorized")
    return business


@router.get("/settings", response_model=ReminderSettingsResponse)
async def get_reminder_settings(
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> ReminderSettingsResponse:
    business = await _get_business_or_401(session, business_id)
    return ReminderSettingsResponse(
        reminders_24h_enabled=business.reminders_24h_enabled,
        reminders_2h_enabled=business.reminders_2h_enabled,
    )


@router.patch("/settings", response_model=ReminderSettingsResponse)
async def update_reminder_settings(
    payload: UpdateReminderSettingsRequest,
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> ReminderSettingsResponse:
    business = await _get_business_or_401(session, business_id)
    if payload.reminders_24h_enabled is not None:
        business.reminders_24h_enabled = payload.reminders_24h_enabled
    if payload.reminders_2h_enabled is not None:
        business.reminders_2h_enabled = payload.reminders_2h_enabled
    await session.commit()
    return ReminderSettingsResponse(
        reminders_24h_enabled=business.reminders_24h_enabled,
        reminders_2h_enabled=business.reminders_2h_enabled,
    )
