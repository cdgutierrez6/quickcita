"""Configuración de la aplicación — fail-fast en el arranque.

`settings = Settings()` se instancia a nivel de módulo: si falta o es
inválida una variable obligatoria (sobre todo `QUICKCITA_MASTER_KEY`), el
`import app.config` falla INMEDIATAMENTE con un error claro, en vez de que
el servicio arranque "bien" y explote la primera vez que alguien intente
cifrar/descifrar un secreto en producción.
"""

from __future__ import annotations

import base64

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_MASTER_KEY_SIZE_BYTES = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"

    # postgresql+asyncpg://user:pass@host:port/db — sin default: sin esto no
    # hay servicio, así que debe fallar si no está seteado.
    database_url: str

    # Clave maestra AES-256 (32 bytes) en base64 — ver infrastructure/crypto.py.
    quickcita_master_key: str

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


settings = Settings()
