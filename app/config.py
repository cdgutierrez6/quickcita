"""Configuración de la aplicación — fail-fast en el arranque, y ÚNICA fuente
de verdad para leer variables de entorno.

`settings = Settings()` se instancia a nivel de módulo: si falta o es
inválida una variable obligatoria (sobre todo `QUICKCITA_MASTER_KEY`), el
`import app.config` falla INMEDIATAMENTE con un error claro, en vez de que
el servicio arranque "bien" y explote la primera vez que alguien intente
cifrar/descifrar un secreto en producción.

Regla de capas: NINGÚN otro módulo (`infrastructure/crypto.py`,
`infrastructure/webhook_signature.py`, etc.) lee `os.environ` directamente.
Todos reciben el valor ya resuelto (y, cuando aplica, ya validado/decodificado
— ver `master_key_bytes` abajo) por inyección desde `settings`. Esto evita que
la misma variable (p. ej. `QUICKCITA_MASTER_KEY`) se parsee y valide en dos
lugares distintos con el riesgo de que se desincronicen.
"""

from __future__ import annotations

import base64

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_MASTER_KEY_SIZE_BYTES = 32
_INTERNAL_API_KEY_MIN_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"

    # postgresql+asyncpg://user:pass@host:port/db — sin default: sin esto no
    # hay servicio, así que debe fallar si no está seteado.
    database_url: str

    # Clave maestra AES-256 (32 bytes) en base64 — ver infrastructure/crypto.py.
    quickcita_master_key: str

    # App Secret global de la app de Meta (Tech Provider, modelo Embedded
    # Signup multi-tenant — RFC-012, decisión cerrada, ver
    # application/ports/signature_verifier.py). Opcional a nivel de Settings
    # porque no todo entorno necesita verificar webhooks de WhatsApp todavía
    # (p. ej. dev local sin integración); el fail-fast de "lo necesito y no
    # está" vive en el adaptador que lo consume
    # (infrastructure/webhook_signature.py::MetaCloudApiVerifier), no aquí.
    quickcita_meta_app_secret: str | None = None

    # Verify token del challenge GET de verificación de Meta (RFC-005) — NO
    # es el App Secret (eso firma el POST); es un string arbitrario que se
    # configura igual en el Meta Developer Portal y aquí, para que Meta
    # confirme que es dueño del callback URL antes de empezar a mandar
    # eventos. Opcional por el mismo motivo que quickcita_meta_app_secret.
    quickcita_meta_webhook_verify_token: str | None = None

    # Auth Token de Twilio — reservado para cuando TwilioVerifier deje de
    # estar pendiente de implementación (decisión de negocio #2). Se agrega
    # ya el campo en Settings para que, el día que se complete el adaptador,
    # no haga falta tocar esta capa de configuración.
    quickcita_twilio_auth_token: str | None = None

    # --- RFC-010: onboarding interno ---------------------------------
    # Header X-Internal-Api-Key que protege interfaces/http/internal/
    # onboarding_router.py. Sin valor configurado, el router NO se monta
    # (ver internal_api_enabled) — nunca expuesto "porque sí" en una ruta
    # pública sin protección.
    quickcita_internal_api_key: str | None = None
    # Flag explícito además del api_key: montar el router de onboarding es
    # una decisión operativa aparte de "la clave existe". Default False
    # a propósito — hay que decidir expresamente exponerlo, incluso en un
    # entorno donde ya se configuró la api_key.
    internal_api_enabled: bool = False

    # --- RFC-009 (hallazgo del juez): topología real de despliegue -------
    # `interfaces/http/admin/auth_router.py::_client_ip` usa
    # `request.client.host` para la clave del rate limiter de login
    # (`LoginRateLimiter`). Detrás de Traefik como reverse proxy (decisión
    # YA tomada de la arquitectura del VPS del portafolio de micro-apps,
    # ver `devops-hostinger-senior`), ese `request.client.host` SIEMPRE es
    # la IP del proxy, NUNCA la del cliente real — sin esto, el rate
    # limiter ve una sola IP (la de Traefik) para TODOS los clientes, lo
    # que en la práctica junta a todos los usuarios bajo la misma clave de
    # rate limit (falsos positivos) o, peor, hace que el rate limit nunca
    # distinga clientes.
    #
    # Lista separada por comas de las IPs/hosts del/los proxy(s) en los que
    # SÍ se confía para reescribir `request.client`/`scheme` a partir de
    # `X-Forwarded-For`/`X-Forwarded-Proto` (ver
    # `app/main.py::create_app` -> `ProxyHeadersMiddleware`). Default
    # `None` == lista vacía == **no se confía en NADA** — es el default
    # seguro: sin configurar esto explícitamente, el middleware es un
    # no-op (nunca reescribe el cliente) y el rate limiter sigue viendo la
    # IP de conexión directa tal cual, documentado como gap explícito. En
    # PRODUCCIÓN esto DEBE configurarse con la IP real del contenedor/red
    # de Traefik, o el rate limiter seguirá viendo la IP del proxy para
    # todos los clientes (ver README -> "Gaps abiertos de RFC-009").
    quickcita_trusted_proxy_hosts: str | None = None

    # --- RFC-011: alertas por email (SMTP simple, decisión de negocio #3) --
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_use_tls: bool = True
    alert_email_to: str | None = None

    # --- Hardening: flujo de "olvidé mi contraseña" ---------------------
    # Origen público del panel Next.js — `interfaces/http/admin/
    # auth_router.py::request_password_reset` lo usa para armar el link
    # `{panel_base_url}/reset-password?token=...` que
    # `infrastructure/email.py::send_password_reset_email` manda. Default
    # de dev local (mismo puerto que `panel/package.json::dev`, 3000);
    # EN PRODUCCIÓN debe configurarse al dominio público real del panel —
    # con el default de dev, el link enviado en producción apuntaría a
    # localhost y nunca funcionaría para el usuario.
    panel_base_url: str = "http://localhost:3000"

    @field_validator("quickcita_master_key")
    @classmethod
    def _validate_master_key(cls, value: str) -> str:
        if not value:
            raise ValueError("QUICKCITA_MASTER_KEY no puede estar vacía.")
        try:
            decoded = base64.b64decode(value, validate=True)
        except Exception as exc:  # noqa: BLE001 — se re-lanza como ValueError tipado.
            raise ValueError("QUICKCITA_MASTER_KEY debe ser base64 válido.") from exc
        if len(decoded) != _MASTER_KEY_SIZE_BYTES:
            raise ValueError(
                f"QUICKCITA_MASTER_KEY debe decodificar a "
                f"{_MASTER_KEY_SIZE_BYTES} bytes; se obtuvieron {len(decoded)}."
            )
        return value

    @field_validator("quickcita_internal_api_key")
    @classmethod
    def _validate_internal_api_key_strength(cls, value: str | None) -> str | None:
        """Mismo patrón fail-fast que `quickcita_master_key` (RFC-010): esta
        key protege la creación de `business_profile` + su admin owner
        (`interfaces/http/internal/onboarding_router.py`), así que una key
        débil es tan grave como una master key débil — no tiene sentido
        exigir 32 bytes allá y aceptar cualquier string corto aquí. A
        diferencia de `quickcita_master_key` (obligatoria), esta es
        opcional: `None` sigue siendo válido (ver docstring del campo), solo
        se valida la FORTALEZA cuando SÍ se configura un valor."""
        if value is None:
            return value
        if len(value) < _INTERNAL_API_KEY_MIN_LENGTH:
            raise ValueError(
                f"QUICKCITA_INTERNAL_API_KEY debe tener al menos "
                f"{_INTERNAL_API_KEY_MIN_LENGTH} caracteres; se obtuvieron {len(value)}."
            )
        return value

    @property
    def master_key_bytes(self) -> bytes:
        """Clave maestra ya decodificada de base64 a bytes crudos.

        Resuelta UNA sola vez aquí (el `field_validator` de arriba ya probó
        que decodifica a 32 bytes válidos) — `infrastructure/crypto.py` recibe
        este valor por inyección y no vuelve a leer ni decodificar
        `QUICKCITA_MASTER_KEY` por su cuenta.
        """
        return base64.b64decode(self.quickcita_master_key)

    @property
    def trusted_proxy_hosts(self) -> list[str]:
        """`quickcita_trusted_proxy_hosts` ya parseada a lista (separador
        `,`, espacios recortados, vacíos descartados) — lo que espera
        `ProxyHeadersMiddleware(trusted_hosts=...)` en `app/main.py`.
        Lista vacía (default, nada configurado) == no confiar en ningún
        proxy, ver el docstring del campo."""
        if not self.quickcita_trusted_proxy_hosts:
            return []
        return [
            host.strip()
            for host in self.quickcita_trusted_proxy_hosts.split(",")
            if host.strip()
        ]


settings = Settings()
