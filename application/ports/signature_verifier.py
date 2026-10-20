"""Puerto de verificación de firma de webhooks.

SOLO el contrato (`Protocol`) vive aquí — ningún adaptador concreto. Las
implementaciones (`MetaCloudApiVerifier`, `TwilioVerifier`) viven en
`infrastructure/webhook_signature.py`: `application/ports/` es la capa que
DEFINE contratos, `infrastructure/` es la que los IMPLEMENTA contra proveedores
externos reales. Mezclar ambos en el mismo módulo rompe la regla de capas de
Clean Architecture (una implementación concreta no debería poder importarse
desde donde se importa el contrato que otras capas usan para desacoplarse).

Decisión de negocio (RFC-001, ya tomada por Cristian para v1):
    whatsapp_provider='meta_cloud_api' es el default contractual. Twilio queda
    como adaptador secundario: el `Protocol` ya está cerrado, pero
    `TwilioVerifier` NO tiene implementación completa todavía (cotización
    pendiente) — ver `infrastructure/webhook_signature.py::TwilioVerifier`,
    que falla explícito en vez de fingir una validación que nadie ha
    verificado contra la cuenta real.

Modelo de secreto de Meta Cloud API (RFC-012, CERRADO — confirmado por Meta):
    QuickCita opera como "Tech Provider" con UNA sola Meta App propia bajo la
    cual se suscriben las WABAs de cada negocio cliente (modelo estándar de
    Embedded Signup multi-tenant). Por eso hay UN solo App Secret compartido
    (`QUICKCITA_META_APP_SECRET`, resuelto vía `app.config.settings`) para
    validar la firma de TODOS los negocios — a diferencia de Cal.com, donde
    cada negocio resuelve su propio `cal_com_webhook_secret_enc` (RFC-001
    decisión F). `MetaCloudApiVerifier` NO resuelve un secreto por tenant: usa
    el único valor que le inyecta el caller desde `Settings`, fail-fast si
    viene vacío.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable


class SignatureVerificationConfigError(RuntimeError):
    """El verificador no puede operar: falta configuración obligatoria.

    Fail-fast: se lanza al CONSTRUIR el verificador (no en el primer webhook
    que llegue), para que un despliegue mal configurado truene en el arranque
    y no en producción con tráfico real. Es parte del CONTRATO del puerto
    (cualquier adaptador que lo implemente debe lanzar esta excepción ante
    configuración inválida), por eso vive junto al `Protocol` y no en
    `infrastructure/`.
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
