"""Puerto de verificación de firma de webhooks + adaptadores Meta/Twilio.

Decisión de negocio (RFC-001, ya tomada por Cristian para v1):
    whatsapp_provider='meta_cloud_api' es el default contractual. Twilio queda
    como adaptador secundario: el `Protocol` ya está cerrado, pero
    `TwilioVerifier` NO tiene implementación completa todavía (cotización
    pendiente) — ver `verify()` abajo, que falla explícito en vez de fingir
    una validación que nadie ha verificado contra la cuenta real.

Investigación de firma de Meta (citada, ver README → "Investigación: firma de
Meta Cloud API"):
    `X-Hub-Signature-256` se firma con HMAC-SHA256 usando el **App Secret de
    la app de Meta** — un secreto a nivel de App, no por WABA ni por número de
    teléfono (developers.facebook.com/docs/graph-api/webhooks/getting-started,
    sección "Validating Payloads"). Todas las WABAs suscritas a esa misma app
    comparten ese único secreto.

Implicación para QuickCita (⚠️ ASUNCIÓN ABIERTA — pendiente confirmar con
Cristian antes de cerrar RFC-012, ver README):
    Si QuickCita opera como "Tech Provider" con UNA sola Meta App propia bajo
    la cual se suscriben las WABAs de cada negocio cliente (modelo estándar de
    Embedded Signup multi-tenant), entonces hay UN solo App Secret compartido
    para validar la firma de TODOS los negocios — a diferencia de Cal.com,
    donde cada negocio resuelve su propio `cal_com_webhook_secret_enc` (RFC-001
    decisión F). Por eso `MetaCloudApiVerifier` NO resuelve un secreto por
    tenant: usa una sola variable de entorno, fail-fast si falta.
    Si el modelo real fuera "cada negocio con su propia Meta App", este
    contrato cambia (pasaría a necesitar lookup por tenant, igual que Cal.com)
    y haría falta revisar esta clase — no es un detalle de implementación
    menor, es una decisión de arquitectura.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Mapping
from typing import Protocol, runtime_checkable


class SignatureVerificationConfigError(RuntimeError):
    """El verificador no puede operar: falta configuración obligatoria.

    Fail-fast: se lanza al CONSTRUIR el verificador (no en el primer webhook
    que llegue), para que un despliegue mal configurado truene en el arranque
    y no en producción con tráfico real.
    """


@runtime_checkable
class SignatureVerifier(Protocol):
    """Contrato común para verificar la firma de un webhook entrante.

    Deliberadamente mínimo y por-request (sin estado de negocio): a quién
    pertenece el webhook (qué `business_id`) se resuelve en la capa HTTP
    ANTES o DESPUÉS de esta verificación según el proveedor, no aquí.

    `url` es opcional porque Meta firma solo el cuerpo crudo, pero algunos
    esquemas de firma (p. ej. el de Twilio) firman sobre la URL completa de
    callback además del cuerpo — dejar el hueco en el contrato evita que el
    día de mañana se tenga que romper la interfaz para añadir Twilio de
    verdad.
    """

    def verify(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        url: str | None = None,
    ) -> bool:
        """Devuelve True si la firma del webhook es válida. No lanza por firma
        inválida (eso lo decide el caller, normalmente un 401/403) — solo
        lanza `SignatureVerificationConfigError` si el verificador mismo está
        mal configurado."""
        ...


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
    módulo — un solo secreto para todos los tenants, no por-negocio).
    """

    _HEADER_NAME = "X-Hub-Signature-256"
    _PREFIX = "sha256="

    def __init__(self, app_secret: str | None = None) -> None:
        # app_secret explícito solo para tests; en producción SIEMPRE viene
        # de la env var (fail-fast si falta, nunca un fallback silencioso).
        secret = app_secret if app_secret is not None else os.environ.get(
            "QUICKCITA_META_APP_SECRET"
        )
        if not secret:
            raise SignatureVerificationConfigError(
                "QUICKCITA_META_APP_SECRET no está configurada. "
                "MetaCloudApiVerifier no puede operar sin el App Secret de Meta."
            )
        self._secret = secret.encode("utf-8")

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
