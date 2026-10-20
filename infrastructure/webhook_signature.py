"""Adaptadores concretos del puerto `SignatureVerifier`
(`application/ports/signature_verifier.py`) contra proveedores reales de
WhatsApp Business.

Viven en `infrastructure/` y no en `application/ports/` porque son
IMPLEMENTACIONES contra un proveedor externo concreto (Meta, Twilio), no el
contrato en sí — ver el docstring del módulo del puerto para la justificación
de la separación de capas.

Ninguno de los dos adaptadores lee variables de entorno directamente: el
secreto ya resuelto (string, o `None` si no está configurado) se inyecta por
el constructor. `app.config.settings` es la única fuente de verdad para leer
`QUICKCITA_META_APP_SECRET` / `QUICKCITA_TWILIO_AUTH_TOKEN` — el caller que
ensambla estos adaptadores (wiring de la app) es quien lee `settings` y pasa
el valor aquí. Esto evita que la validación/parseo de configuración quede
duplicada en dos lugares (ver también `infrastructure/crypto.py`).

Investigación de firma de Meta (citada, ver README → "Investigación: firma de
Meta Cloud API"):
    `X-Hub-Signature-256` se firma con HMAC-SHA256 usando el **App Secret de
    la app de Meta** — un secreto a nivel de App, no por WABA ni por número de
    teléfono (developers.facebook.com/docs/graph-api/webhooks/getting-started,
    sección "Validating Payloads"). Todas las WABAs suscritas a esa misma app
    comparten ese único secreto.

Modelo de tenancy de Meta (RFC-012, CERRADO — ver docstring del puerto): UNA
sola Meta App propia de QuickCita, un solo App Secret global para todos los
negocios. Ya no es una asunción abierta.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping

from application.ports.signature_verifier import SignatureVerificationConfigError


def _header(headers: Mapping[str, str], name: str) -> str | None:
    """Lookup case-insensitive: los headers HTTP no son case-sensitive, pero
    `Mapping[str, str]` sí lo es por defecto en Python."""
    name_lower = name.lower()
    for key, value in headers.items():
        if key.lower() == name_lower:
            return value
    return None


class MetaCloudApiVerifier:
    """Verifica `X-Hub-Signature-256` con el App Secret global de la cuenta
    de desarrollador de Meta (ver nota de arquitectura en el docstring del
    módulo del puerto — un solo secreto para todos los tenants, decisión
    cerrada).
    """

    _HEADER_NAME = "X-Hub-Signature-256"
    _PREFIX = "sha256="

    def __init__(self, app_secret: str | None) -> None:
        # app_secret ya resuelto por el caller desde `app.config.settings`
        # (`settings.quickcita_meta_app_secret`) — este adaptador no lee
        # variables de entorno, solo valida fail-fast que le hayan inyectado
        # algo utilizable.
        if not app_secret:
            raise SignatureVerificationConfigError(
                "QUICKCITA_META_APP_SECRET no está configurada. "
                "MetaCloudApiVerifier no puede operar sin el App Secret de Meta."
            )
        self._secret = app_secret.encode("utf-8")

    def verify(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        url: str | None = None,  # noqa: ARG002 — Meta no firma la URL, solo el body.
    ) -> bool:
        signature_header = _header(headers, self._HEADER_NAME)
        if not signature_header or not signature_header.startswith(self._PREFIX):
            return False

        received_digest = signature_header[len(self._PREFIX) :]
        expected_digest = hmac.new(
            self._secret, raw_body, hashlib.sha256
        ).hexdigest()

        # compare_digest: comparación en tiempo constante, evita timing attacks.
        return hmac.compare_digest(received_digest, expected_digest)


class TwilioVerifier:
    """Adaptador secundario para WhatsApp vía Twilio — Protocol cerrado,
    implementación PENDIENTE (decisión de negocio #2: cotización de Twilio
    todavía no resuelta para v1).

    No se improvisa el algoritmo de firma de Twilio (HMAC-SHA1 sobre URL +
    parámetros ordenados, codificado distinto al de Meta) sin haberlo
    verificado contra la documentación oficial y una cuenta real — hacerlo
    a medias sería peor que no tenerlo, porque daría una falsa sensación de
    seguridad. `verify()` falla explícito en vez de validar "a medias".
    """

    def __init__(self, auth_token: str | None = None) -> None:
        # Igual que MetaCloudApiVerifier: el caller inyecta el valor ya
        # resuelto desde `settings.quickcita_twilio_auth_token`, este
        # adaptador no lee env vars por su cuenta.
        self._auth_token = auth_token

    def verify(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        url: str | None = None,
    ) -> bool:
        raise NotImplementedError(
            "TwilioVerifier: pendiente de implementación (decisión de negocio "
            "#2 — cotización de Twilio no resuelta para v1). No usar en "
            "producción. Cuando se implemente: HMAC-SHA1 sobre la URL de "
            "callback + parámetros POST ordenados alfabéticamente, con el "
            "Auth Token de la subcuenta de Twilio — verificar contra la "
            "documentación oficial de Twilio antes de cerrar, no reusar la "
            "lógica de Meta."
        )
