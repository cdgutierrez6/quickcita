"""Cifrado simétrico de secretos en reposo (decisión G, ya tomada).

AES-256-GCM vía `cryptography.hazmat`. AAD = business_id: esto ata
criptográficamente cada secreto cifrado a UN negocio — un token descifrado
con el `business_id` de OTRO negocio falla (`InvalidTag`), aunque ambos usen
la misma `QUICKCITA_MASTER_KEY`. Esto es exactamente el tipo de invariante
frágil que la REGLA #9 pide probar, no comentar (ver tests/test_crypto.py).

Fail-fast: si `QUICKCITA_MASTER_KEY` falta o no es una clave de 32 bytes en
base64, cualquier intento de cifrar/descifrar lanza de inmediato — nunca un
fallback silencioso a una clave por defecto.
"""

from __future__ import annotations

import base64
import os
import secrets
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY_ENV_VAR = "QUICKCITA_MASTER_KEY"
_NONCE_SIZE_BYTES = 12  # tamaño recomendado para GCM (96 bits)
_KEY_SIZE_BYTES = 32  # AES-256


class CryptoConfigError(RuntimeError):
    """Falta o es inválida la configuración de cifrado (fail-fast)."""


class SecretDecryptionError(RuntimeError):
    """El descifrado falló: token corrupto, AAD (business_id) equivocado, o
    clave maestra distinta a la que se usó para cifrar. Nunca se expone el
    detalle exacto al caller — solo que falló."""


def _load_master_key() -> bytes:
    raw = os.environ.get(_KEY_ENV_VAR)
    if not raw:
        raise CryptoConfigError(
            f"{_KEY_ENV_VAR} no está configurada. No se puede cifrar/descifrar "
            "sin la clave maestra."
        )
    try:
        key = base64.b64decode(raw, validate=True)
    except Exception as exc:  # noqa: BLE001 — error de config, se re-lanza tipado.
        raise CryptoConfigError(
            f"{_KEY_ENV_VAR} no es base64 válido."
        ) from exc

    if len(key) != _KEY_SIZE_BYTES:
        raise CryptoConfigError(
            f"{_KEY_ENV_VAR} debe decodificar a {_KEY_SIZE_BYTES} bytes "
            f"(AES-256); se obtuvieron {len(key)}."
        )
    return key


def _aad(business_id: UUID | str) -> bytes:
    return str(business_id).encode("utf-8")


def encrypt_secret(plaintext: str, business_id: UUID | str) -> str:
    """Cifra `plaintext` ligado a `business_id` (AAD). Devuelve un token
    opaco en base64 (nonce || ciphertext_con_tag), listo para guardar en
    columnas como `whatsapp_access_token_enc`."""
    key = _load_master_key()
    nonce = secrets.token_bytes(_NONCE_SIZE_BYTES)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), _aad(business_id))
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def decrypt_secret(token: str, business_id: UUID | str) -> str:
    """Descifra un token producido por `encrypt_secret` para el MISMO
    `business_id` con el que se cifró. Lanza `SecretDecryptionError` si el
    token está corrupto, el AAD no coincide (business_id equivocado) o la
    clave maestra cambió."""
    key = _load_master_key()
    try:
        raw = base64.b64decode(token, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise SecretDecryptionError("Token con formato base64 inválido.") from exc

    if len(raw) <= _NONCE_SIZE_BYTES:
        raise SecretDecryptionError("Token demasiado corto para ser válido.")

    nonce, ciphertext = raw[:_NONCE_SIZE_BYTES], raw[_NONCE_SIZE_BYTES:]
    aesgcm = AESGCM(key)
    try:
        plaintext = aesgcm.decrypt(nonce, ciphertext, _aad(business_id))
    except InvalidTag as exc:
        raise SecretDecryptionError(
            "Fallo de autenticación al descifrar (token corrupto, "
            "business_id incorrecto, o clave maestra distinta)."
        ) from exc
    return plaintext.decode("utf-8")
