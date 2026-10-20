"""Excepciones de dominio de QuickCita.

Estas excepciones representan reglas de negocio violadas, no errores técnicos
(timeouts, errores de red, etc. — esos viven en infrastructure/). La capa
interfaces/http/ las traduce a códigos HTTP (ver backend-senior checklist:
409 conflicto de estado, 404 no existe, 422 validación semántica).
"""

from __future__ import annotations


class DomainError(Exception):
    """Base de toda excepción de dominio de QuickCita."""


class SlotNoLongerAvailableError(DomainError):
    """El horario solicitado ya no está disponible para ese staff.

    Disparada cuando el INSERT en `appointments` choca contra el EXCLUDE
    constraint (`staff_id` + `time_range` se solapan con una cita que NO está
    en 'cancelled'/'failed') — es decir, un choque REAL contra la reserva de
    OTRO cliente/servicio, nunca contra un reintento legítimo del mismo
    cliente (ese caso lo intercepta el claim de idempotencia antes de llegar
    aquí). Se traduce a HTTP 409 {"status": "slot_taken"}.
    """


class IdempotentRequestInFlightError(DomainError):
    """Existe un claim de idempotencia abierto (sin `response`) para esta key.

    Significa que el primer intento (propio o de otro worker) todavía está
    en vuelo entre el claim y el cierre atómico. Se traduce a HTTP 409
    {"status": "processing"} — nunca se debe reintentar el INSERT mientras
    este estado persista.
    """


class BusinessNotFoundError(DomainError):
    """No existe un `business_profile` activo para el identificador dado."""


class StaffNotFoundError(DomainError):
    """No existe un `staff` activo para el negocio dado."""


class ServiceNotFoundError(DomainError):
    """No existe un `service` activo para el negocio dado."""


class CustomerNotFoundError(DomainError):
    """No existe un `customer` registrado para el negocio/teléfono dados."""


class InvalidCredentialsError(DomainError):
    """`POST /api/v1/auth/login` con email/password que no coinciden (o el
    email no existe). Se traduce a HTTP 401 genérico — nunca se distingue
    "el email no existe" de "la contraseña es incorrecta", ver
    `application/auth_service.py::authenticate`."""


class RateLimitExceededError(DomainError):
    """Demasiados intentos de login fallidos para la misma combinación
    IP+email dentro de la ventana configurada (v1-simple, en memoria — ver
    `application/auth_service.py::LoginRateLimiter`). Se traduce a HTTP 429."""


class SessionNotFoundError(DomainError):
    """La cookie de sesión del panel admin falta, no corresponde a ninguna
    `admin_sessions` viva, o ya expiró. Se traduce a HTTP 401 genérico —
    ver `interfaces/http/admin/dependencies.py::require_session`."""


class ServiceHasActiveAppointmentsError(DomainError):
    """Se intentó desactivar el ÚNICO `service` activo de un negocio
    mientras todavía tiene citas `pending_provider`/`confirmed` que lo
    referencian. Se traduce a HTTP 409 — ver
    `application/services_catalog_service.py::update_service`."""


class PasswordResetTokenInvalidError(DomainError):
    """El token de `POST /api/v1/auth/password-reset/confirm` no existe,
    ya expiró, o ya se usó — se traduce a HTTP 400 genérico. Igual
    principio que `InvalidCredentialsError`: nunca se distingue CUÁL de
    las tres condiciones falló (filtrar eso ayudaría a un atacante a
    saber si un token es "casi válido" — p. ej. expiró vs. nunca existió)."""


class StaffHasActiveAppointmentsError(DomainError):
    """Se intentó desactivar un `staff` que todavía tiene citas
    `pending_provider`/`confirmed` que lo referencian. Se traduce a HTTP
    409 — ver `application/staff_service.py::update_staff`.

    A diferencia de `ServiceHasActiveAppointmentsError`, esta regla NO
    depende de si es el único staff activo del negocio: cualquier staff
    con citas vivas referenciándolo se rechaza, sin importar cuántos
    otros profesionales activos tenga el negocio (un profesional con una
    cita confirmada mañana no puede desaparecer del panel aunque el
    negocio tenga 10 profesionales más)."""


class ExternalProviderError(DomainError):
    """Un proveedor externo (Cal.com, WhatsApp) falló de forma no recuperable
    dentro de los reintentos permitidos.

    No es un error de dominio puro, pero se modela aquí porque el dominio
    reacciona a él (p. ej. marcar `appointments.status = 'failed'` y disparar
    la alerta RFC-011) sin necesitar conocer detalles de transporte HTTP.
    """

    def __init__(self, provider: str, message: str) -> None:
        self.provider = provider
        super().__init__(f"[{provider}] {message}")


class CalComError(ExternalProviderError):
    """Cal.com v2 falló: error de red/timeout, o la API respondió con un
    status/cuerpo que `infrastructure/calcom/calcom_client.py` no pudo
    traducir a un resultado exitoso. Se modela como subclase de
    `ExternalProviderError` (no una excepción nueva sin relación) porque
    `application/booking_use_case.py` ya sabe reaccionar a cualquier
    `ExternalProviderError` (PASO 3: marcar `appointments.status='failed'` +
    disparar la alerta RFC-011) sin necesitar un `except CalComError` extra
    — un `except ExternalProviderError` de más arriba ya la captura."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__("cal_com", message)
