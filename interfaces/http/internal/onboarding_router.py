"""RFC-010: onboarding interno — crea un `business_profile` + su primer
`admin_user`. Protegido con el header `X-Internal-Api-Key`
(`settings.quickcita_internal_api_key`, comparación en tiempo constante).

Este router NUNCA se monta incondicionalmente: `app/main.py` solo lo incluye
si `settings.internal_api_enabled` es `True` **y** hay una
`quickcita_internal_api_key` configurada — las dos cosas a la vez, fail-fast
si se pidió habilitarlo sin clave (ver `app/main.py::create_app`). La
dependencia `require_internal_api_key` de abajo es una segunda capa de
defensa (defense in depth): aunque alguien forzara el montaje, cada request
sigue exigiendo el header.
"""

from __future__ import annotations

import hmac
import re
from uuid import UUID

from argon2 import PasswordHasher
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from infrastructure.db.models import AdminUser, BusinessProfile
from interfaces.http.dependencies import get_session

_password_hasher = PasswordHasher()


async def require_internal_api_key(
    x_internal_api_key: str | None = Header(default=None),
) -> None:
    configured_key = settings.quickcita_internal_api_key
    if not configured_key or not x_internal_api_key:
        raise HTTPException(status_code=401, detail="unauthorized")
    if not hmac.compare_digest(x_internal_api_key, configured_key):
        raise HTTPException(status_code=401, detail="unauthorized")


_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CreateBusinessRequest(BaseModel):
    business_name: str = Field(min_length=1, max_length=200)
    timezone: str = "America/Bogota"
    # `str` + validador propio en vez de `pydantic.EmailStr`: ese tipo
    # requiere la dependencia opcional `email-validator`, no instalada en
    # este proyecto (REGLA #2: no añadir deps sin justificar — un regex
    # de formato básico alcanza para este caso de uso interno).
    admin_email: str = Field(min_length=3, max_length=320)
    admin_password: str = Field(min_length=12, max_length=256)

    @field_validator("admin_email")
    @classmethod
    def _validate_email_format(cls, value: str) -> str:
        if not _EMAIL_PATTERN.match(value):
            raise ValueError("admin_email no tiene un formato de email válido.")
        return value


class CreateBusinessResponse(BaseModel):
    business_id: UUID
    admin_user_id: UUID


router = APIRouter(
    prefix="/internal/v1/businesses",
    tags=["internal"],
    dependencies=[Depends(require_internal_api_key)],
)


@router.post("", status_code=201, response_model=CreateBusinessResponse)
async def create_business(
    payload: CreateBusinessRequest,
    session: AsyncSession = Depends(get_session),
) -> CreateBusinessResponse:
    password_hash = _password_hasher.hash(payload.admin_password)

    business = BusinessProfile(name=payload.business_name, timezone=payload.timezone)
    session.add(business)
    await session.flush()  # necesitamos business.id antes de crear el admin.

    admin_user = AdminUser(
        business_id=business.id,
        email=payload.admin_email,
        password_hash=password_hash,
        role="owner",
    )
    session.add(admin_user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        # idx_admin_users_email_lower (UNIQUE sobre lower(email)) —
        # mensaje genérico al cliente, el detalle solo en el log.
        raise HTTPException(status_code=409, detail="email_already_exists") from exc

    return CreateBusinessResponse(business_id=business.id, admin_user_id=admin_user.id)
