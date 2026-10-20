"""Cifrado simétrico de secretos en reposo (decisión G, ya tomada).

AES-256-GCM vía `cryptography.hazmat`. AAD = `f"{business_id}:{field_name}"`:
esto ata criptográficamente cada secreto cifrado a UN negocio Y a UNA columna
concreta — un token descifrado con el `business_id` correcto pero el
`field_name` equivocado (p. ej. mover el ciphertext de
`whatsapp_access_token_enc` a `cal_com_api_key_enc` del MISMO negocio) también
falla (`InvalidTag`), no solo cuando cambia el `business_id`. Antes el AAD
solo incluía `business_id`, lo que dejaba mover un ciphertext entre columnas
del mismo negocio sin que `decrypt_secret()` lo detectara. Esto es exactamente
el tipo de invariante frágil que la REGLA #9 pide probar, no comentar (ver
tests/test_crypto.py).

La clave maestra NO se lee de `os.environ` aquí: el caller la inyecta ya
resuelta (bytes) desde `app.config.settings.master_key_bytes` — única fuente
de verdad para leer/validar `QUICKCITA_MASTER_KEY` (ver docstring de
`app/config.py`). Este módulo solo valida, como defensa adicional de la
propia primitiva criptográfica, que los bytes que recibió tengan el tamaño
correcto para AES-256 — no vuelve a tocar variables de entorno.
"""

from __future__ import annotations

import base64
import secrets
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_SIZE_BYTES = 12  # tamaño recomendado para GCM (96 bits)
_KEY_SIZE_BYTES = 32  # AES-256


class CryptoConfigError(RuntimeError):
    """La clave maestra inyectada no es utilizable (tamaño incorrecto).

    No se lanza por variables de entorno faltantes — eso ya lo valida
    `app.config.Settings` al arrancar la app (única fuente de verdad). Esto
    es una defensa adicional por si algún caller construye/inyecta los bytes
    de la clave por otro camino que no sea `settings.master_key_bytes`.
    """


class SecretDecryptionError(RuntimeError):
    """El descifrado falló: token corrupto, AAD (business_id + field_name)
    equivocado, o clave maestra distinta a la que se usó para cifrar. Nunca
    se expone el detalle exacto al caller — solo que falló."""


def _validate_master_key(key: bytes) -> None:
    if len(key) != _KEY_SIZE_BYTES:
        raise CryptoConfigError(
            f"La clave maestra debe tener {_KEY_SIZE_BYTES} bytes (AES-256); "
            f"se recibieron {len(key)}."
        )


def _aad(business_id: UUID | str, field_name: str) -> bytes:
    if not field_name:
        raise CryptoConfigError("field_name no puede estar vacío (AAD incompleto).")
    return f"{business_id}:{field_name}".encode("utf-8")


def encrypt_secret(
    plaintext: str,
    business_id: UUID | str,
    field_name: str,
    *,
    master_key: bytes,
) -> str:
    """Cifra `plaintext` ligado a `business_id` + `field_name` (AAD). Devuelve
    un token opaco en base64 (nonce || ciphertext_con_tag), listo para guardar
    en columnas como `whatsapp_access_token_enc`.

    `field_name` debe ser estable para esa columna (p. ej. el nombre literal
    de la columna destino: `"whatsapp_access_token_enc"`) — se vuelve a
    exigir, idéntico, en `decrypt_secret()`.
    `master_key` es la clave ya resuelta (bytes), normalmente
    `app.config.settings.master_key_bytes`.
    """
    _validate_master_key(master_key)
    nonce = secrets.token_bytes(_NONCE_SIZE_BYTES)
    aesgcm = AESGCM(master_key)
    ciphertext = aesgcm.encrypt(
        nonce, plaintext.encode("utf-8"), _aad(business_id, field_name)
    )
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def decrypt_secret(
    token: str,
    business_id: UUID | str,
    field_name: str,
    *,
    master_key: bytes,
) -> str:
    """Descifra un token producido por `encrypt_secret` para el MISMO
    `business_id` y `field_name` con los que se cifró. Lanza
    `SecretDecryptionError` si el token está corrupto, el AAD no coincide
    (business_id o field_name equivocados) o la clave maestra cambió."""
    _validate_master_key(master_key)
    try:
        raw = base64.b64decode(token, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise SecretDecryptionError("Token con formato base64 inválido.") from exc

    if len(raw) <= _NONCE_SIZE_BYTES:
        raise SecretDecryptionError("Token demasiado corto para ser válido.")

    nonce, ciphertext = raw[:_NONCE_SIZE_BYTES], raw[_NONCE_SIZE_BYTES:]
    aesgcm = AESGCM(master_key)
    try:
        plaintext = aesgcm.decrypt(nonce, ciphertext, _aad(business_id, field_name))
    except InvalidTag as exc:
        raise SecretDecryptionError(
            "Fallo de autenticación al descifrar (token corrupto, "
            "business_id/field_name incorrecto, o clave maestra distinta)."
        ) from exc
    return plaintext.decode("utf-8")
