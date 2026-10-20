"""RFC-009: schemas de respuesta HTTP compartidos entre routers de
`interfaces/http/admin/` — evita que `services_router.py` y
`staff_router.py` se importen entre sí solo para reusar `ServiceResponse`
(acoplamiento router-a-router innecesario; ambos dependen de este módulo
compartido, nunca uno del otro)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class ServiceResponse(BaseModel):
    id: UUID
    name: str
    duration_minutes: int
    price_cents: int
    cal_com_event_type_id: str | None
    is_active: bool

    model_config = {"from_attributes": True}


class StaffResponse(BaseModel):
    id: UUID
    full_name: str
    cal_com_user_id: str | None
    is_active: bool

    model_config = {"from_attributes": True}


class AppointmentResponse(BaseModel):
    id: UUID
    staff_id: UUID
    customer_id: UUID
    service_id: UUID
    starts_at: datetime
    ends_at: datetime
    status: str
    cal_com_booking_uid: str | None

    model_config = {"from_attributes": True}
