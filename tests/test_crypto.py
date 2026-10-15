"""El AAD=business_id de infrastructure/crypto.py es un invariante frágil
(REGLA #9: "lo que hay que recordarlo para no romperlo es un test, no una
nota") — si alguien lo quita "para simplificar", un secreto cifrado para el
negocio A se podría descifrar con el business_id del negocio B. Este test
falla fuerte si eso pasa.
"""

from __future__ import annotations

import base64
import os
import uuid

import pytest

os.environ.setdefault(
    "QUICKCITA_MASTER_KEY", base64.b64encode(os.urandom(32)).decode()
)

from infrastructure.crypto import (  # noqa: E402
    CryptoConfigError,
    SecretDecryptionError,
    decrypt_secret,
    encrypt_secret,
)


def test_round_trip_same_business_id() -> None:
    business_id = uuid.uuid4()
    token = encrypt_secret("super-secreto-whatsapp", business_id)
    assert decrypt_secret(token, business_id) == "super-secreto-whatsapp"


def test_decrypt_with_wrong_business_id_fails() -> None:
    owner = uuid.uuid4()
    attacker = uuid.uuid4()
    token = encrypt_secret("super-secreto-whatsapp", owner)
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(token, attacker)


def test_missing_master_key_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QUICKCITA_MASTER_KEY", raising=False)
    with pytest.raises(CryptoConfigError):
        encrypt_secret("x", uuid.uuid4())


def test_master_key_wrong_size_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "QUICKCITA_MASTER_KEY", base64.b64encode(os.urandom(16)).decode()
    )
    with pytest.raises(CryptoConfigError):
        encrypt_secret("x", uuid.uuid4())
