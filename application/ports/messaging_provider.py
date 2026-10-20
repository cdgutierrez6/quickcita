"""Puerto de mensajería saliente de WhatsApp. SOLO el `Protocol` — la única
implementación hoy es `infrastructure/whatsapp/stub_messaging_provider.py`
(persiste lo que habría enviado, sin tocar ninguna API real). El envío real
(RFC-006) sigue bloqueado por cotización del BSP — ver docstring del stub.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class MessagingProvider(Protocol):
    """Contrato para mensajería saliente de WhatsApp. Deliberadamente
    orientado a los 3 patrones de mensaje que el bot necesita, no a un
    "send" genérico: cada proveedor real (Meta Cloud API, Twilio) modela
    botones/templates distinto, y forzar un único método genérico
    trasladaría ese detalle a cada caller en vez de resolverlo aquí."""

    async def send_buttons(
        self, to: str, body: str, options: list[tuple[str, str]]
    ) -> str:
        """Envía `body` con botones de respuesta rápida. `options` es
        `[(id, etiqueta), ...]`. Devuelve el `provider_message_id` que
        asignó el proveedor (para poder correlacionar logs/entregas)."""
        ...

    async def send_text(self, to: str, body: str) -> str:
        """Mensaje de texto libre. Devuelve el `provider_message_id`."""
        ...

    async def send_template(self, to: str, template_name: str, params: dict) -> str:
        """Mensaje de plantilla pre-aprobada (requerido por WhatsApp fuera
        de la ventana de 24h de conversación). Devuelve el
        `provider_message_id`."""
        ...
