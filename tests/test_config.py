"""Valida que `app.config.Settings` sea la ÚNICA fuente de verdad para
`QUICKCITA_MASTER_KEY`: debe fallar rápido (fail-fast) si la variable falta,
no es base64 válido, o no decodifica a 32 bytes (AES-256).

Esta validación vivía antes (duplicada) dentro de
`infrastructure/crypto.py::_load_master_key()`, que leía `os.environ`
directamente — movida aquí porque ahora `crypto.py` solo recibe los bytes ya
resueltos por inyección (ver docstring de `app/config.py` y de
`infrastructure/crypto.py`).

Nota: `import app.config` dispara `settings = Settings()` a nivel de módulo
(fail-fast real de la app) — por eso seteamos `DATABASE_URL` /
`QUICKCITA_MASTER_KEY` con valores dummy válidos ANTES del import, para que
el singleton del módulo se construya sin error. Los tests de abajo no usan
ese singleton: construyen su propia instancia de `Settings(...)` con los
valores que quieren probar.
"""

from __future__ import annotations

import base64
import os

import pytest
from pydantic import ValidationError

os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://user:pass@localhost:5432/dummy"
)
os.environ.setdefault(
    "QUICKCITA_MASTER_KEY", base64.b64encode(os.urandom(32)).decode()
)

from app.config import Settings  # noqa: E402

_VALID_DATABASE_URL = "postgresql+asyncpg://user:pass@localhost:5432/dummy"


def test_master_key_valid_resolves_to_32_bytes() -> None:
    key_b64 = base64.b64encode(os.urandom(32)).decode()
    settings = Settings(database_url=_VALID_DATABASE_URL, quickcita_master_key=key_b64)
    assert len(settings.master_key_bytes) == 32


def test_missing_master_key_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QUICKCITA_MASTER_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(database_url=_VALID_DATABASE_URL)


def test_empty_master_key_fails_fast() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url=_VALID_DATABASE_URL, quickcita_master_key="")


def test_master_key_not_base64_fails_fast() -> None:
    with pytest.raises(ValidationError):
        Settings(
            database_url=_VALID_DATABASE_URL,
            quickcita_master_key="esto no es base64 válido!!",
        )


def test_master_key_wrong_size_fails_fast() -> None:
    wrong_size_b64 = base64.b64encode(os.urandom(16)).decode()
    with pytest.raises(ValidationError):
        Settings(database_url=_VALID_DATABASE_URL, quickcita_master_key=wrong_size_b64)


def test_meta_app_secret_and_twilio_token_default_to_none() -> None:
    """Ambos son opcionales a nivel de Settings (el fail-fast de "lo
    necesito y no está" vive en el adaptador que los consume, no aquí)."""
    settings = Settings(
        database_url=_VALID_DATABASE_URL,
        quickcita_master_key=base64.b64encode(os.urandom(32)).decode(),
    )
    assert settings.quickcita_meta_app_secret is None
    assert settings.quickcita_twilio_auth_token is None


def test_internal_api_key_defaults_to_none() -> None:
    """Opcional a nivel de Settings (RFC-010): el router de onboarding
    simplemente no se monta si no hay key — ver `app/main.py`."""
    settings = Settings(
        database_url=_VALID_DATABASE_URL,
        quickcita_master_key=base64.b64encode(os.urandom(32)).decode(),
    )
    assert settings.quickcita_internal_api_key is None


def test_internal_api_key_long_enough_is_accepted() -> None:
    settings = Settings(
        database_url=_VALID_DATABASE_URL,
        quickcita_master_key=base64.b64encode(os.urandom(32)).decode(),
        quickcita_internal_api_key="a" * 32,
    )
    assert settings.quickcita_internal_api_key == "a" * 32


def test_internal_api_key_too_short_fails_fast() -> None:
    """Mismo patrón fail-fast que `quickcita_master_key`: una key que
    protege la creación de business_profile + admin owner (RFC-010) no
    puede ser un string corto cualquiera."""
    with pytest.raises(ValidationError):
        Settings(
            database_url=_VALID_DATABASE_URL,
            quickcita_master_key=base64.b64encode(os.urandom(32)).decode(),
            quickcita_internal_api_key="demasiado-corta",  # 16 chars < 32
        )
