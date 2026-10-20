"""RFC-011: logging estructurado JSON. Sin dependencia nueva
(`python-json-logger` o similar) a propósito — un `logging.Formatter`
estándar de la librería estándar ya alcanza para lo que pide la tarea, y
`REGLA #2` del proyecto exige justificar cualquier dependencia nueva; esto
no la necesita.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

_RESERVED_LOG_RECORD_ATTRS = frozenset(logging.LogRecord(
    "", 0, "", 0, "", (), None
).__dict__.keys()) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """Una línea JSON por log record. Cualquier campo pasado vía
    `logger.info(msg, extra={...})` se incluye tal cual (son los campos NO
    reservados de `LogRecord`) — así cada caller puede agregar
    `business_id`, `appointment_id`, etc. sin que este formatter necesite
    saber de antemano qué campos existen."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for key, value in record.__dict__.items():
            if key not in _RESERVED_LOG_RECORD_ATTRS:
                payload[key] = value
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_json_logging(level: int = logging.INFO) -> None:
    """Reemplaza los handlers del root logger por uno que escribe JSON a
    stdout. Idempotente: llamarla más de una vez no duplica handlers (p.
    ej. si `create_app()` se invoca más de una vez en tests)."""
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
