"""RFC-009: `POST /api/v1/auth/login` | `/logout`, `GET /api/v1/auth/me`.

Auth por cookie de sesión httpOnly+Secure+SameSite=Lax, sesión
server-side (decisión ya tomada: NUNCA JWT en localStorage) — toda la
lógica vive en `application/auth_service.py`; este router es delgado:
valida el payload, delega, y traduce el resultado a la cookie HTTP + el
código de estado.

⚠️ `SameSite=Lax` exige que el panel y esta API compartan el mismo origen
(vía reverse proxy) para v1 — ya decidido, documentado, NO se implementa
CSRF token todavía (eso es una decisión explícita de alcance de esta
tarea, no un olvido).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from application import auth_service
from domain.errors import (
    InvalidCredentialsError,
    PasswordResetTokenInvalidError,
    RateLimitExceededError,
)
from infrastructure.db.models import BusinessProfile
from interfaces.http.admin.dependencies import require_session
from interfaces.http.dependencies import get_session

router = APIRouter(prefix="/api/v1/auth", tags=["admin-auth"])


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class LoginResponse(BaseModel):
    business_id: UUID
    business_name: str


class MeResponse(BaseModel):
    business_id: UUID
    business_name: str
    owner_contact_email: str | None


class PasswordResetRequestRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    # Mínimo defensivo razonable para una contraseña NUEVA — el login
    # (LoginRequest.password arriba) solo valida contra un hash YA
    # existente, así que su min_length=1 no aplica aquí: esto es el único
    # punto del sistema donde se CREA un password nuevo fuera del
    # onboarding interno.
    new_password: str = Field(min_length=8, max_length=256)


def _client_ip(request: Request) -> str:
    # `request.client` puede ser None en algunos transports de test; nunca
    # en producción detrás de un servidor HTTP real.
    return request.client.host if request.client else "unknown"


def _set_session_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=auth_service.SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=int(auth_service.SESSION_TTL.total_seconds()),
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> LoginResponse:
    key = auth_service.rate_limit_key(client_ip=_client_ip(request), email=payload.email)

    try:
        auth_service.login_rate_limiter.check(key, email=payload.email)
    except RateLimitExceededError:
        raise HTTPException(status_code=429, detail="too_many_attempts") from None

    try:
        authenticated = await auth_service.authenticate(
            session, email=payload.email, password=payload.password
        )
    except InvalidCredentialsError:
        auth_service.login_rate_limiter.record_failure(key, email=payload.email)
        # 401 genérico — nunca revela si el email existe (ver docstring de
        # application/auth_service.py::authenticate).
        raise HTTPException(status_code=401, detail="invalid_credentials") from None

    auth_service.login_rate_limiter.reset(key, email=payload.email)
    raw_token = await auth_service.create_session(session, authenticated.admin_user_id)
    _set_session_cookie(response, raw_token)

    return LoginResponse(
        business_id=authenticated.business_id, business_name=authenticated.business_name
    )


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> None:
    raw_token = request.cookies.get(auth_service.SESSION_COOKIE_NAME)
    if raw_token:
        await auth_service.delete_session(session, raw_token)
    response.delete_cookie(auth_service.SESSION_COOKIE_NAME, path="/")


@router.get("/me", response_model=MeResponse)
async def me(
    business_id: UUID = Depends(require_session),
    session: AsyncSession = Depends(get_session),
) -> MeResponse:
    business = await session.get(BusinessProfile, business_id)
    if business is None:
        # No debería pasar: require_session ya resolvió este business_id
        # desde una sesión viva (ver docstring de ese módulo). Tratarlo
        # como no-autorizado es más seguro que un 500 sin contexto.
        raise HTTPException(status_code=401, detail="unauthorized")

    owner_contact_email = await auth_service.get_owner_contact_email(session, business_id)
    return MeResponse(
        business_id=business.id,
        business_name=business.name,
        owner_contact_email=owner_contact_email,
    )


# --------------------------------------------------------------------- #
# Hardening: "olvidé mi contraseña".
# --------------------------------------------------------------------- #


@router.post("/password-reset/request", status_code=202)
async def request_password_reset(
    payload: PasswordResetRequestRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> None:
    """SIEMPRE 202 genérico — nunca revela si el email existe (mismo
    principio que `/login`). Dos rate limits, los DOS consultados ANTES
    de saber si el email existe (mismo motivo de timing-uniforme que ya
    cubría el de email): `password_reset_rate_limiter` (solo-email) y
    `password_reset_ip_rate_limiter` (solo-IP, hardening MEDIO — ver su
    docstring en `application/auth_service.py`: sin él, una sola IP podía
    escanear/enumerar la base completa de emails probando uno tras otro,
    porque el límite por email nunca se agota si cada intento usa un
    email distinto).

    El envío del email se agenda con `BackgroundTasks` en vez de
    esperarlo aquí (hardening MEDIO/seguridad — ver docstring de
    `auth_service.deliver_password_reset_email`): así el 202 sale de
    inmediato sin importar si el `admin_user` existe, cerrando el canal
    de timing que antes delataba su existencia por la LATENCIA de la
    respuesta."""
    client_ip = _client_ip(request)
    try:
        auth_service.password_reset_rate_limiter.check_and_record(payload.email)
        auth_service.password_reset_ip_rate_limiter.check_and_record(client_ip)
    except RateLimitExceededError:
        raise HTTPException(status_code=429, detail="too_many_attempts") from None

    reset_link_base = f"{settings.panel_base_url.rstrip('/')}/reset-password"
    job = await auth_service.request_password_reset(
        session, email=payload.email, reset_link_base=reset_link_base
    )
    if job is not None:
        background_tasks.add_task(auth_service.deliver_password_reset_email, job)
    return None


@router.post("/password-reset/confirm", status_code=204)
async def confirm_password_reset(
    payload: PasswordResetConfirmRequest,
    session: AsyncSession = Depends(get_session),
) -> None:
    try:
        await auth_service.confirm_password_reset(
            session, raw_token=payload.token, new_password=payload.new_password
        )
    except PasswordResetTokenInvalidError:
        # 400 genérico — nunca distingue "no existe" de "expiró" de "ya
        # se usó" (ver docstring de PasswordResetTokenInvalidError).
        raise HTTPException(status_code=400, detail="invalid_reset_token") from None
