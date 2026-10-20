"""El AAD de infrastructure/crypto.py (`business_id:field_name`) es un
invariante frágil (REGLA #9: "lo que hay que recordarlo para no romperlo es
un test, no una nota") — si alguien lo quita "para simplificar", un secreto
cifrado para el negocio A se podría descifrar con el business_id de otro
negocio, y uno cifrado para una columna del negocio A se podría mover y
descifrar en OTRA columna del MISMO negocio. Estos tests fallan fuerte si
cualquiera de los dos pasa.

La clave maestra ya NO se lee de `os.environ` dentro de este módulo (ver
infrastructure/crypto.py): los tests generan sus propios bytes de clave y los
inyectan explícitamente, igual que haría `app.config.settings.master_key_bytes`
en producción. El fail-fast de "la env var falta / no es base64 válido de 32
bytes" se prueba en tests/test_config.py, donde vive esa validación ahora
(única fuente de verdad: app.config.Settings).
"""

from __future__ import annotations

import os
import uuid

import pytest

from infrastructure.crypto import (
    CryptoConfigError,
    SecretDecryptionError,
    decrypt_secret,
    encrypt_secret,
)

_FIELD = "whatsapp_access_token_enc"
_OTHER_FIELD = "cal_com_api_key_enc"


def _random_key() -> bytes:
    return os.urandom(32)


def test_round_trip_same_business_id_and_field() -> None:
    business_id = uuid.uuid4()
    key = _random_key()
    token = encrypt_secret(
        "super-secreto-whatsapp", business_id, _FIELD, master_key=key
    )
    assert (
        decrypt_secret(token, business_id, _FIELD, master_key=key)
        == "super-secreto-whatsapp"
    )


def test_decrypt_with_wrong_business_id_fails() -> None:
    owner = uuid.uuid4()
    attacker = uuid.uuid4()
    key = _random_key()
    token = encrypt_secret("super-secreto-whatsapp", owner, _FIELD, master_key=key)
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(token, attacker, _FIELD, master_key=key)


def test_decrypt_with_wrong_field_name_fails() -> None:
    """Fix del punto 2 (AAD incompleto): un ciphertext cifrado para
    `whatsapp_access_token_enc` no debe poder moverse a
    `cal_com_api_key_enc` del MISMO business_id y descifrarse ahí."""
    business_id = uuid.uuid4()
    key = _random_key()
    token = encrypt_secret("super-secreto-whatsapp", business_id, _FIELD, master_key=key)
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(token, business_id, _OTHER_FIELD, master_key=key)


def test_master_key_wrong_size_fails_fast() -> None:
    with pytest.raises(CryptoConfigError):
        encrypt_secret("x", uuid.uuid4(), _FIELD, master_key=os.urandom(16))


def test_decrypt_with_wrong_master_key_fails() -> None:
    business_id = uuid.uuid4()
    token = encrypt_secret(
        "super-secreto-whatsapp", business_id, _FIELD, master_key=_random_key()
    )
    with pytest.raises(SecretDecryptionError):
        decrypt_secret(token, business_id, _FIELD, master_key=_random_key())
