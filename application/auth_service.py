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

import asyncio
import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHash
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from domain.errors import (
    InvalidCredentialsError,
    PasswordResetTokenInvalidError,
    RateLimitExceededError,
    SessionNotFoundError,
)
from infrastructure.db.models import AdminSession, AdminUser, BusinessProfile, PasswordResetToken
from infrastructure.email import EmailSendError, send_password_reset_email

logger = logging.getLogger("quickcita.auth")

SESSION_COOKIE_NAME = "qc_admin_session"
SESSION_TTL = timedelta(days=7)
_SESSION_TOKEN_BYTES = 32

PASSWORD_RESET_TTL = timedelta(hours=1)
_PASSWORD_RESET_TOKEN_BYTES = 32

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

    def _prune(self, key: str, now: datetime) -> list[datetime]:
        attempts = _prune_sliding_window(
            self._failures.get(key, []), window=self._window, now=now
        )
        self._failures[key] = attempts
        return attempts

    def _prune_email_only(self, email_key: str, now: datetime) -> list[datetime]:
        attempts = _prune_sliding_window(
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


def _prune_sliding_window(
    attempts: list[datetime], *, window: timedelta, now: datetime
) -> list[datetime]:
    """Única fuente de verdad de la poda de ventana deslizante — usada
    tanto por `LoginRateLimiter` como por `EmailRateLimiter` (reset de
    password). Antes vivía como método estático de `LoginRateLimiter`;
    se sube a nivel de módulo porque ahora son DOS limitadores los que la
    necesitan (REGLA #9: una sola fuente de verdad, sin duplicación)."""
    cutoff = now - window
    return [t for t in attempts if t > cutoff]


class IpRateLimiter:
    """Ventana deslizante en memoria, por IP del cliente — SIN email.

    Mismo propósito que `EmailRateLimiter` pero con la clave de
    agrupación invertida: ahí el ataque que importa frenar es "¿cuántos
    emails le llegaron a esta víctima?" (sin importar desde qué IP se
    pidieron); aquí es "¿cuántas solicitudes salieron de esta IP?" (sin
    importar a qué email apuntaron) — cierra el otro lado del mismo
    problema (hallazgo de hardening, MEDIO): `EmailRateLimiter` solo, por
    sí mismo, nunca frena a un atacante que reparte sus intentos entre
    MUCHOS emails distintos (cada email nuevo empieza su propio contador
    en cero) — una sola IP podría escanear/enumerar la base completa de
    `admin_users` probando un email tras otro sin chocar jamás contra
    ese límite. Mismo principio direccional que las dos ventanas de
    `LoginRateLimiter` (ver ese docstring), aplicado aquí como DOS
    limitadores independientes en vez de un único contador con dos
    claves, porque a diferencia del login no existe una clave compuesta
    `ip:email` en este flujo (el 429 debe tener el mismo timing exista o
    no el email, ver `EmailRateLimiter`).

    `POST /api/v1/auth/password-reset/request` (ver
    `interfaces/http/admin/auth_router.py`) consulta AMBOS limitadores
    (`password_reset_rate_limiter` + `password_reset_ip_rate_limiter`)
    antes de saber si el email existe.

    Reusa `_prune_sliding_window` (única fuente de verdad de la poda,
    REGLA #9) en vez de reimplementarla — misma limitación v1-simple
    documentada en `LoginRateLimiter` (en memoria, un diccionario por
    proceso, sin Redis), no repetida aquí."""

    def __init__(self, *, max_attempts: int, window: timedelta) -> None:
        self._max_attempts = max_attempts
        self._window = window
        self._attempts: dict[str, list[datetime]] = {}

    def check_and_record(self, client_ip: str, *, now: datetime | None = None) -> None:
        now = now or _utcnow()
        attempts = _prune_sliding_window(
            self._attempts.get(client_ip, []), window=self._window, now=now
        )
        if len(attempts) >= self._max_attempts:
            self._attempts[client_ip] = attempts
            raise RateLimitExceededError(
                f"demasiadas solicitudes de reset de password para ip={client_ip!r}"
            )
        attempts.append(now)
        self._attempts[client_ip] = attempts


class EmailRateLimiter:
    """Ventana deslizante en memoria, por email normalizado — SIN IP.

    A diferencia de `LoginRateLimiter` (que distingue fallos de intentos
    exitosos, porque el objetivo es frenar fuerza bruta de credenciales),
    este limitador cuenta CUALQUIER intento (`check_and_record` suma el
    intento actual de una vez, no hay un `record_failure` separado) — el
    objetivo acá es frenar SPAM de emails hacia una víctima (reset de
    password RFC-hardening), no fuerza bruta: cada solicitud, exista o no
    el email detrás, cuesta un correo real si se deja sin límite.

    Por lo mismo tampoco tiene una clave `ip:email` — el ataque que
    importa frenar es "¿cuántos emails le llegaron a esta víctima?", no
    "¿desde dónde los pidieron?". `check_and_record` se llama ANTES de
    saber si el email existe (ver
    `interfaces/http/admin/auth_router.py::request_password_reset`),
    para que el 429 tenga el MISMO timing/comportamiento exista o no la
    cuenta — igual principio que el 401 genérico de login, aplicado al
    429: ninguna señal observable debe filtrar existencia.

    v1-simple a propósito, mismo diccionario-por-proceso que
    `LoginRateLimiter` — limitación de multi-instancia documentada igual
    (ver ese docstring), no repetida aquí."""

    def __init__(self, *, max_attempts: int, window: timedelta) -> None:
        self._max_attempts = max_attempts
        self._window = window
        self._attempts: dict[str, list[datetime]] = {}

    def check_and_record(self, email: str, *, now: datetime | None = None) -> None:
        now = now or _utcnow()
        key = _normalize_email(email)
        attempts = _prune_sliding_window(
            self._attempts.get(key, []), window=self._window, now=now
        )
        if len(attempts) >= self._max_attempts:
            self._attempts[key] = attempts
            raise RateLimitExceededError(
                f"demasiadas solicitudes de reset de password para email={key!r}"
            )
        attempts.append(now)
        self._attempts[key] = attempts


# Singletons de proceso — mismo patrón que `_password_hasher` arriba: una
# sola instancia reusada, no una nueva por request. Los routers importan
# estas instancias directamente (no una fábrica) precisamente para que
# los contadores persistan entre requests dentro del mismo proceso.
login_rate_limiter = LoginRateLimiter()
# 5 solicitudes/hora por email — más laxo que el contador ip:email del
# login (no es fuerza bruta, es spam de bandeja de entrada), pero real:
# sin límite, cualquiera podría bombardear el correo de un admin
# repitiendo este POST.
password_reset_rate_limiter = EmailRateLimiter(max_attempts=5, window=timedelta(hours=1))
# IP-only (hardening, MEDIO) — mirror de `password_reset_rate_limiter`
# pero agrupado por IP sin importar el email (ver docstring de
# `IpRateLimiter`). Más laxo que el email-only (20 vs 5) a propósito: una
# IP compartida real (oficina, NAT de varios empleados) puede generar
# varias solicitudes legítimas de distintos admins; igual de bajo que
# para que escanear mecánicamente la base completa de emails desde una
# sola IP sea impracticable mucho antes de completarla.
password_reset_ip_rate_limiter = IpRateLimiter(max_attempts=20, window=timedelta(hours=1))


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


# --------------------------------------------------------------------- #
# Hardening: "olvidé mi contraseña" — RFC password-reset.
# --------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class PasswordResetEmailJob:
    """Lo que `request_password_reset` devuelve cuando el `admin_user`
    existe — el caller (`auth_router.py`) lo agenda con
    `BackgroundTasks.add_task(deliver_password_reset_email, job)` DESPUÉS
    de responder 202 (ver docstring de `deliver_password_reset_email` para
    el porqué)."""

    admin_user_id: UUID
    to_email: str
    reset_link: str


async def request_password_reset(
    session: AsyncSession, *, email: str, reset_link_base: str
) -> PasswordResetEmailJob | None:
    """`POST /api/v1/auth/password-reset/request`. El caller (router)
    SIEMPRE responde 202 genérico sin importar qué devuelve esta función
    — nunca revela si el email existe (mismo principio que
    `authenticate`). El rate limit por email (`password_reset_rate_limiter`)
    y por IP (`password_reset_ip_rate_limiter`) se consultan en el router
    ANTES de llegar aquí, para que el 429 tenga el MISMO timing exista o
    no la cuenta.

    Si el `admin_user` existe: genera un token de alta entropía
    (`secrets.token_urlsafe`), guarda SOLO su hash sha256 (ver docstring
    de `infrastructure/db/models.py::PasswordResetToken` — no es un
    password, es un token de 256 bits), arma el link (`reset_link_base` +
    `?token=...`, ambos parámetros resueltos por el caller — esta función
    nunca lee `app.config.settings` directamente, regla de capas del
    resto de `application/`) y devuelve un `PasswordResetEmailJob` — YA
    NO manda el email ella misma (hardening, MEDIO/seguridad: ver
    docstring de `deliver_password_reset_email` para el canal de timing
    que esto cierra).

    Si NO existe: no toca la DB en absoluto — ni siquiera un `INSERT`
    descartado, para no dejar ningún rastro distinguible entre "existe" y
    "no existe" más allá del propio contenido de la respuesta (que ya es
    idéntico) — y devuelve `None`, para que el router no agende ningún
    envío."""
    result = await session.execute(
        select(AdminUser.id, AdminUser.email).where(
            func.lower(AdminUser.email) == _normalize_email(email)
        )
    )
    row = result.first()
    if row is None:
        return None

    admin_user_id, real_email = row
    raw_token = secrets.token_urlsafe(_PASSWORD_RESET_TOKEN_BYTES)
    session.add(
        PasswordResetToken(
            admin_user_id=admin_user_id,
            token_hash=_hash_token(raw_token),
            expires_at=_utcnow() + PASSWORD_RESET_TTL,
        )
    )
    await session.commit()

    reset_link = f"{reset_link_base.rstrip('/')}?token={raw_token}"
    return PasswordResetEmailJob(
        admin_user_id=admin_user_id, to_email=real_email, reset_link=reset_link
    )


async def deliver_password_reset_email(job: PasswordResetEmailJob) -> None:
    """Envía el email de `job` — pensado para correr como
    `fastapi.BackgroundTasks` DESPUÉS de que el router ya mandó el 202
    (ver `interfaces/http/admin/auth_router.py::request_password_reset`).

    Hardening (hallazgo del security-auditor, MEDIO): aunque
    `send_password_reset_email` ya corría en `asyncio.to_thread` (no
    bloqueaba el event loop), seguía corriendo DENTRO del ciclo
    request/response — así que el tiempo HASTA el 202 seguía dependiendo
    de si había un email real que mandar: existía -> la respuesta
    esperaba hasta 10s de SMTP; no existía -> respondía de inmediato. Esa
    diferencia de LATENCIA es en sí misma un canal de timing que delata
    si la cuenta existe, el mismo tipo de fuga que el 401 genérico de
    `authenticate` y el 429 de mismo-timing de `EmailRateLimiter` ya
    cierran por otros lados — dejar este abierto los volvía inútiles. Con
    `BackgroundTasks`, el 202 sale ANTES de que este código corra, así
    que el tiempo de respuesta ya no puede distinguir los dos casos (ver
    `tests/integration/test_admin_password_reset.py::test_the_http_response_is_sent_before_the_background_email_delivery_runs`).

    Un fallo de envío acá YA NO puede afectar ninguna respuesta HTTP (ya
    se mandó) — se loguea con el `admin_user_id` (nunca el token crudo)
    para que alguien pueda investigar/reenviar manualmente, mismo
    principio que antes."""
    try:
        # `send_password_reset_email` es síncrona (smtplib, hasta 10s de
        # timeout) — correrla directo bloquearía el event loop completo,
        # mismo motivo que `asyncio.to_thread(send_alert_email, ...)` en
        # `application/booking_use_case.py`.
        await asyncio.to_thread(
            send_password_reset_email, to_email=job.to_email, reset_link=job.reset_link
        )
    except EmailSendError as exc:
        logger.error(
            "password_reset_email_failed",
            extra={"admin_user_id": str(job.admin_user_id), "error": str(exc)},
        )


async def confirm_password_reset(
    session: AsyncSession, *, raw_token: str, new_password: str
) -> None:
    """`POST /api/v1/auth/password-reset/confirm`. Valida hash + expiry +
    no-usado — lanza `PasswordResetTokenInvalidError` (-> HTTP 400
    genérico) si CUALQUIERA de las tres condiciones falla, sin distinguir
    cuál (mismo principio que `SessionNotFoundError`/`InvalidCredentialsError`).

    Si es válido: hashea `new_password` con argon2 (mismo `_password_hasher`
    que `authenticate`), actualiza `admin_users.password_hash`, marca el
    token usado (`used_at`, no se puede reusar), e INVALIDA TODAS las
    sesiones activas de ese `admin_user` (borra sus filas de
    `admin_sessions`) — fuerza re-login en todos los dispositivos tras un
    reset: si alguien más tenía una sesión secuestrada, este reset la
    cierra también, no solo cambia el password."""
    token_hash = _hash_token(raw_token)
    now = _utcnow()
    # `.with_for_update()` bloqueante — mismo patrón TOCTOU ya cerrado en
    # `staff_service.py::_lock_owned_staff` y
    # `services_catalog_service.py::_lock_and_count_active_services`, que
    # se había quedado sin aplicar aquí (hallazgo del juez, MAYOR): sin
    # el lock, dos confirmaciones concurrentes con el MISMO token raw
    # (p. ej. el link de reset abierto en dos pestañas, o un reintento de
    # red duplicado) podían leer las DOS `used_at=None` al mismo tiempo,
    # pasar el chequeo de abajo, y las DOS terminar con 204 — dejando el
    # password en un estado ambiguo entre dos valores nuevos distintos y
    # el token "usado dos veces". Con el lock, la segunda transacción
    # espera a que la primera comitee y relee `used_at` YA actualizado ->
    # choca con `PasswordResetTokenInvalidError` (400) sin importar cuál
    # gane la carrera — ver
    # `tests/integration/test_admin_password_reset.py::test_concurrent_confirm_with_the_same_token_only_one_succeeds`.
    result = await session.execute(
        select(PasswordResetToken)
        .where(PasswordResetToken.token_hash == token_hash)
        .with_for_update()
    )
    token_row = result.scalar_one_or_none()
    if (
        token_row is None
        or token_row.used_at is not None
        or token_row.expires_at <= now
    ):
        raise PasswordResetTokenInvalidError(
            "token de reset inválido, expirado o ya usado"
        )

    admin_user = await session.get(AdminUser, token_row.admin_user_id)
    if admin_user is None:
        # No debería ocurrir (ON DELETE CASCADE borraría este token si el
        # admin_user se borrara) — tratarlo igual que un token inválido en
        # vez de un 500 sin contexto.
        raise PasswordResetTokenInvalidError("admin_user del token ya no existe")

    admin_user.password_hash = _password_hasher.hash(new_password)
    token_row.used_at = now
    await session.execute(
        AdminSession.__table__.delete().where(
            AdminSession.admin_user_id == admin_user.id
        )
    )
    await session.commit()
