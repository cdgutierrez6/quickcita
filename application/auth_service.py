"""RFC-009: autenticación del panel admin — sesión server-side con cookie
httpOnly+Secure+SameSite=Lax (decisión ya tomada: NUNCA JWT en localStorage).

Toda la lógica de negocio de login/logout/resolución de sesión vive aquí;
`interfaces/http/admin/auth_router.py` y
`interfaces/http/admin/dependencies.py` son delgados y delegan en este
módulo (mismo principio de capas que el resto del repo — ver
`application/booking_use_case.py`).

Contraseñas: argon2 (ya en dependencias, `PasswordHasher` — igual que
`interfaces/http/internal/onboarding_router.py`). El token de sesión NO es
un password: es un string de alta entropía (`secrets.token_urlsafe`), así
que hashearlo con sha256 (barato, sin salt por fila) es correcto — ver
`domain/errors.py::SessionNotFoundError` y el docstring de
`infrastructure/db/models.py::AdminSession`. Un atacante que robara la fila
`admin_sessions` igual no podría reconstruir el token original a partir del
hash (sha256 es resistente a preimagen); lo que argon2 defiende (fuerza
bruta offline contra un secreto de baja entropía elegido por un humano) no
aplica a un token de 32 bytes aleatorios.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHash
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from domain.errors import InvalidCredentialsError, RateLimitExceededError, SessionNotFoundError
from infrastructure.db.models import AdminSession, AdminUser, BusinessProfile

SESSION_COOKIE_NAME = "qc_admin_session"
SESSION_TTL = timedelta(days=7)
_SESSION_TOKEN_BYTES = 32

_password_hasher = PasswordHasher()


@dataclass(frozen=True, slots=True)
class AuthenticatedAdmin:
    admin_user_id: UUID
    business_id: UUID
    business_name: str


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------- #
# Rate limiting — v1-simple, en memoria (decisión ya tomada: "no hace
# falta Redis para v1").
# --------------------------------------------------------------------- #


class LoginRateLimiter:
    """DOS ventanas deslizantes en memoria, independientes:

    1. **`_failures`** — por clave `f"{ip}:{email_lower}"` (ver
       `rate_limit_key`), `max_attempts`/`window` (default 5/15min). Rápida
       y estricta: frena fuerza bruta LOCAL (un atacante insistiendo desde
       la MISMA IP contra el mismo email).
    2. **`_email_only_failures`** — por `email_lower` SOLO, sin IP (ver
       `_normalize_email`), `email_only_max_attempts`/`email_only_window`
       (default 25/1h). Más laxa a propósito (un negocio real con varios
       empleados que se equivocan de contraseña desde IPs distintas no debe
       bloquearse con el mismo umbral agresivo que el contador #1), pero
       REAL: existe precisamente para frenar fuerza bruta DISTRIBUIDA.

    **Por qué dos contadores y no uno**: el contador #1 es evadible rotando
    IP contra el mismo email (un atacante con un pool de proxies/VPN, o
    IPv6 con /64 fácil de rotar, nunca acumula dos fallos en la MISMA clave
    `ip:email` — cada IP nueva empieza su propio contador en cero). El
    contador #2 cierra ESE gap: agrupa los fallos por email sin importar la
    IP, así que rotar IP ya no resetea el progreso del atacante hacia el
    bloqueo. `check()` bloquea (`RateLimitExceededError`) si CUALQUIERA de
    los dos contadores se agotó — ambos deben estar libres para pasar.

    v1-simple a propósito (igual que antes): un diccionario por proceso,
    sin persistencia ni coordinación entre instancias — limitación conocida
    de escalado horizontal, documentada, no un descuido; la migración a un
    store compartido (Redis INCR+EXPIRE) es trabajo futuro fuera de alcance.

    Sin lock explícito: cada método es síncrono (sin `await` en medio), así
    que dentro de un solo proceso asyncio de un hilo no hay ventana de
    carrera entre leer y escribir cualquiera de los dos diccionarios.
    """

    def __init__(
        self,
        *,
        max_attempts: int = 5,
        window: timedelta = timedelta(minutes=15),
        email_only_max_attempts: int = 25,
        email_only_window: timedelta = timedelta(hours=1),
    ) -> None:
        self._max_attempts = max_attempts
        self._window = window
        self._email_only_max_attempts = email_only_max_attempts
        self._email_only_window = email_only_window
        self._failures: dict[str, list[datetime]] = {}
        self._email_only_failures: dict[str, list[datetime]] = {}

    @staticmethod
    def _prune_list(
        attempts: list[datetime], *, window: timedelta, now: datetime
    ) -> list[datetime]:
        cutoff = now - window
        return [t for t in attempts if t > cutoff]

    def _prune(self, key: str, now: datetime) -> list[datetime]:
        attempts = self._prune_list(
            self._failures.get(key, []), window=self._window, now=now
        )
        self._failures[key] = attempts
        return attempts

    def _prune_email_only(self, email_key: str, now: datetime) -> list[datetime]:
        attempts = self._prune_list(
            self._email_only_failures.get(email_key, []),
            window=self._email_only_window,
            now=now,
        )
        self._email_only_failures[email_key] = attempts
        return attempts

    def check(self, key: str, *, email: str, now: datetime | None = None) -> None:
        """Lanza `RateLimitExceededError` si CUALQUIERA de los dos
        contadores (`ip:email` o solo-`email`) ya agotó sus intentos dentro
        de su ventana vigente. Debe llamarse ANTES de verificar la
        contraseña — un atacante no debe poder seguir probando contraseñas
        indefinidamente solo porque cada intento individual falla rápido."""
        now = now or _utcnow()
        if len(self._prune(key, now)) >= self._max_attempts:
            raise RateLimitExceededError(
                f"demasiados intentos de login (ip:email) para key={key!r}"
            )
        email_key = _normalize_email(email)
        if len(self._prune_email_only(email_key, now)) >= self._email_only_max_attempts:
            raise RateLimitExceededError(
                f"demasiados intentos de login (solo-email, IP rotada) para "
                f"email={email_key!r}"
            )

    def record_failure(
        self, key: str, *, email: str, now: datetime | None = None
    ) -> None:
        now = now or _utcnow()
        self._prune(key, now)
        self._failures.setdefault(key, []).append(now)

        email_key = _normalize_email(email)
        self._prune_email_only(email_key, now)
        self._email_only_failures.setdefault(email_key, []).append(now)

    def reset(self, key: str, *, email: str) -> None:
        """Se llama tras un login EXITOSO — un admin que por fin acertó su
        contraseña no debe seguir cargando los intentos fallidos previos en
        NINGUNO de los dos contadores."""
        self._failures.pop(key, None)
        self._email_only_failures.pop(_normalize_email(email), None)


def _normalize_email(email: str) -> str:
    return email.strip().lower()


# Singleton de proceso — mismo patrón que `_password_hasher` arriba: un
# solo `PasswordHasher`/`LoginRateLimiter` reusado, no uno nuevo por
# request. `interfaces/http/admin/auth_router.py` importa esta instancia
# directamente (no una fábrica) precisamente para que los contadores
# persistan entre requests dentro del mismo proceso.
login_rate_limiter = LoginRateLimiter()


def rate_limit_key(*, client_ip: str, email: str) -> str:
    return f"{client_ip}:{_normalize_email(email)}"


# --------------------------------------------------------------------- #
# Login
# --------------------------------------------------------------------- #


async def authenticate(
    session: AsyncSession, *, email: str, password: str
) -> AuthenticatedAdmin:
    """Verifica email/password contra `admin_users` (lookup por
    `lower(email)`, igual al índice `idx_admin_users_email_lower`).

    Lanza `InvalidCredentialsError` tanto si el email no existe como si la
    contraseña no coincide — nunca se distingue el caso al cliente (mismo
    principio que `interfaces/http/webhooks/calcom_webhook.py` con el
    404 genérico de `business_id`)."""
    # `func.lower(...) == lower(...)` en vez de `.ilike(...)`: ilike trata
    # `%`/`_` como wildcards de SQL LIKE, lo que haría que un email con esos
    # caracteres (válidos en el local-part, p. ej. "a_b@x.com") matchee de
    # forma incorrecta. Esta comparación es exactamente la misma que evalúa
    # `idx_admin_users_email_lower` (UNIQUE sobre lower(email)).
    result = await session.execute(
        select(AdminUser, BusinessProfile)
        .join(BusinessProfile, BusinessProfile.id == AdminUser.business_id)
        .where(func.lower(AdminUser.email) == email.strip().lower())
    )
    row = result.first()
    if row is None:
        # No revelar que el email no existe: seguimos al verify con un hash
        # dummy para que el tiempo de respuesta no distinga "no existe" de
        # "existe pero la contraseña está mal" (defensa contra timing
        # attacks de enumeración de usuarios).
        try:
            _password_hasher.verify(_DUMMY_HASH, password)
        except (VerifyMismatchError, VerificationError, InvalidHash):
            pass
        raise InvalidCredentialsError("email no encontrado")

    admin_user, business = row

    try:
        _password_hasher.verify(admin_user.password_hash, password)
    except VerifyMismatchError as exc:
        raise InvalidCredentialsError("password no coincide") from exc
    except (VerificationError, InvalidHash) as exc:
        # Hash corrupto/con formato inesperado en DB — un fallo de
        # verificación por un dato roto es igual de "no autorizado" para
        # quien llama, el detalle real va solo al log del caller.
        raise InvalidCredentialsError("hash de password inválido") from exc

    return AuthenticatedAdmin(
        admin_user_id=admin_user.id,
        business_id=business.id,
        business_name=business.name,
    )


# Hash argon2 válido pero de una contraseña que nadie puede tener (no es un
# secreto: es solo para que `_password_hasher.verify` haga trabajo
# criptográfico comparable al camino real, ver comentario en `authenticate`).
_DUMMY_HASH = PasswordHasher().hash(secrets.token_urlsafe(32))


async def create_session(session: AsyncSession, admin_user_id: UUID) -> str:
    """Crea la fila `admin_sessions` y devuelve el token CRUDO (el único
    momento en que existe fuera de la cookie del navegador) — el caller
    (`auth_router.py`) lo pone en `Set-Cookie` y nunca lo loguea."""
    raw_token = secrets.token_urlsafe(_SESSION_TOKEN_BYTES)
    admin_session = AdminSession(
        admin_user_id=admin_user_id,
        token_hash=_hash_token(raw_token),
        expires_at=_utcnow() + SESSION_TTL,
    )
    session.add(admin_session)
    await session.commit()
    return raw_token


async def delete_session(session: AsyncSession, raw_token: str) -> None:
    """Logout: borra la fila de `admin_sessions` si existe. Silencioso si
    el token ya no corresponde a ninguna sesión viva (cookie vieja, o ya se
    cerró sesión antes) — logout siempre "funciona" desde la perspectiva
    del cliente."""
    await session.execute(
        AdminSession.__table__.delete().where(
            AdminSession.token_hash == _hash_token(raw_token)
        )
    )
    await session.commit()


# --------------------------------------------------------------------- #
# Resolución de sesión — usada por require_session en TODOS los routers
# admin.
# --------------------------------------------------------------------- #


async def resolve_business_id(session: AsyncSession, raw_token: str | None) -> UUID:
    """Resuelve la cookie de sesión a un `business_id` — NUNCA del cliente,
    siempre de `admin_sessions` (ver docstring de
    `interfaces/http/admin/dependencies.py::require_session`).

    Lanza `SessionNotFoundError` si falta la cookie, el token no
    corresponde a ninguna sesión, o la sesión ya expiró. Si la sesión es
    válida, renueva `expires_at` (TTL deslizante: "renovar al usar", ya
    decidido) antes de devolver el `business_id`."""
    if not raw_token:
        raise SessionNotFoundError("sin cookie de sesión")

    token_hash = _hash_token(raw_token)
    now = _utcnow()
    result = await session.execute(
        select(AdminSession.id, AdminUser.business_id)
        .join(AdminUser, AdminUser.id == AdminSession.admin_user_id)
        .where(AdminSession.token_hash == token_hash, AdminSession.expires_at > now)
    )
    row = result.first()
    if row is None:
        raise SessionNotFoundError("sesión inexistente o expirada")

    session_id, business_id = row
    await session.execute(
        AdminSession.__table__.update()
        .where(AdminSession.id == session_id)
        .values(expires_at=now + SESSION_TTL)
    )
    await session.commit()
    return business_id


async def get_owner_contact_email(session: AsyncSession, business_id: UUID) -> str | None:
    """Email del `admin_user` con `role='owner'` del negocio — es el dato
    que expone `GET /api/v1/auth/me` como `owner_contact_email`. Se resuelve
    por `business_id` (no por el admin actualmente logueado): el contacto
    del negocio es el mismo sin importar si hoy inició sesión el owner o un
    `staff_admin`. `None` solo es posible si el negocio no tiene ningún
    owner — no debería ocurrir (el onboarding siempre crea uno, ver
    `interfaces/http/internal/onboarding_router.py`), pero no es un caso
    para reventar con un 500: el caller decide qué mostrar."""
    result = await session.execute(
        select(AdminUser.email).where(
            AdminUser.business_id == business_id, AdminUser.role == "owner"
        )
    )
    return result.scalars().first()
