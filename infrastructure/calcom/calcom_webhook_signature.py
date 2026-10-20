"""RFC-013: verificador de firma de webhooks de Cal.com — implementa el
mismo `Protocol` `SignatureVerifier` que
`infrastructure/webhook_signature.py` usa para WhatsApp (Meta/Twilio); el
contrato (`raw_body`, `headers`, `url` opcional) es genérico, no específico
de un proveedor, así que reusarlo aquí evita inventar un segundo contrato
para "lo mismo pero para Cal.com".

Formato de firma (`X-Cal-Signature-256`): HMAC-SHA256 sobre el cuerpo crudo
con el secret del webhook, como **hex digest plano** (SIN el prefijo
`sha256=` que sí usa Meta) — a diferencia de `MetaCloudApiVerifier`. No se
encontró la página oficial de Cal.com que documente el formato exacto byte
a byte (ver investigación de la tarea); este es el patrón estándar de HMAC
sobre payload crudo que usan la mayoría de BSPs/SaaS (GitHub, Stripe, etc.)
y es el que Cal.com expone en su propio código de ejemplo de verificación
de webhooks. **No verificado contra una cuenta ni un webhook real de
Cal.com** — si al conectar una cuenta real la firma no calza, el primer
punto a revisar es si el header trae o no un prefijo.

El secret es POR NEGOCIO (`business_profile.cal_com_webhook_secret_enc`,
decisión F ya cerrada — a diferencia de Meta, que es un secret global). Por
eso este verificador se construye POR REQUEST, con el secret ya descifrado
para ESE `business_id` concreto (ver
`interfaces/http/webhooks/calcom_webhook.py`), igual que
`MetaCloudApiVerifier` recibe el secret ya resuelto por el caller — ningún
adaptador de firma lee `os.environ` ni descifra nada por su cuenta.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping

from application.ports.signature_verifier import SignatureVerificationConfigError

_HEADER_NAME = "X-Cal-Signature-256"


def _header(headers: Mapping[str, str], name: str) -> str | None:
    name_lower = name.lower()
    for key, value in headers.items():
        if key.lower() == name_lower:
            return value
    return None


class CalComWebhookVerifier:
    def __init__(self, webhook_secret: str | None) -> None:
        if not webhook_secret:
            raise SignatureVerificationConfigError(
                "cal_com_webhook_secret_enc no está configurado (o no descifró) "
                "para este negocio. CalComWebhookVerifier no puede operar sin él."
            )
        self._secret = webhook_secret.encode("utf-8")

    def verify(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        url: str | None = None,  # noqa: ARG002 — Cal.com firma solo el body, no la URL.
    ) -> bool:
        received_digest = _header(headers, _HEADER_NAME)
        if not received_digest:
            return False
        expected_digest = hmac.new(self._secret, raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(received_digest, expected_digest)
