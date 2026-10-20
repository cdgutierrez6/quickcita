"""`MessagingProvider` que NO manda nada real — RFC-006 (envío real por
WhatsApp) sigue bloqueado por cotización del BSP (decisión de negocio #2,
ver README). Este stub persiste lo que SE HABRÍA enviado, para poder
desarrollar y probar todo el flujo (confirmaciones, recordatorios,
cancelaciones) sin depender de esa cotización ni tocar ninguna API real de
Meta/Twilio.

Persistencia elegida: un archivo JSON Lines (`.jsonl`) en disco — una línea
por mensaje "enviado", append-only. Se prefirió sobre una tabla nueva de
Postgres porque este stub es deliberadamente temporal (se descarta el día
que RFC-006 se implemente de verdad) y una tabla nueva implicaría una
migración de schema para algo que no debe sobrevivir a RFC-006 — más
simple y más barato de borrar después sin dejar residuo en la DB.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

logger = logging.getLogger("quickcita.whatsapp.stub")

_DEFAULT_LOG_PATH = Path("var/stub_whatsapp_outbox.jsonl")


@dataclass
class StubMessagingProvider:
    """Implementa `application.ports.messaging_provider.MessagingProvider`
    sin tocar ninguna API real. `log_path` es configurable (tests usan un
    `tmp_path`, no `var/` del repo)."""

    log_path: Path = field(default_factory=lambda: _DEFAULT_LOG_PATH)

    def __post_init__(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def _append(self, record: dict) -> str:
        provider_message_id = f"stub-{uuid4()}"
        record = {
            **record,
            "provider_message_id": provider_message_id,
            "sent_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        logger.info("stub_whatsapp_send", extra={"kind": record["kind"], "to": record["to"]})
        return provider_message_id

    async def send_buttons(self, to: str, body: str, options: list[tuple[str, str]]) -> str:
        return self._append(
            {"kind": "buttons", "to": to, "body": body, "options": list(options)}
        )

    async def send_text(self, to: str, body: str) -> str:
        return self._append({"kind": "text", "to": to, "body": body})

    async def send_template(self, to: str, template_name: str, params: dict) -> str:
        return self._append(
            {"kind": "template", "to": to, "template_name": template_name, "params": params}
        )
