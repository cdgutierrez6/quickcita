"""MetaCloudApiVerifier: firma válida/invalida y fail-fast de configuración.
TwilioVerifier: debe fallar explícito (NotImplementedError), nunca fingir
una validación — ver decisión de negocio #2 en el README.
"""

from __future__ import annotations

import hashlib
import hmac

import pytest

from application.ports.signature_verifier import (
    MetaCloudApiVerifier,
    SignatureVerificationConfigError,
    TwilioVerifier,
)


def _sign(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_meta_verifier_accepts_valid_signature() -> None:
    verifier = MetaCloudApiVerifier(app_secret="test-app-secret")
    body = b'{"object":"whatsapp_business_account"}'
    headers = {"X-Hub-Signature-256": _sign("test-app-secret", body)}
    assert verifier.verify(raw_body=body, headers=headers) is True


def test_meta_verifier_rejects_tampered_body() -> None:
    verifier = MetaCloudApiVerifier(app_secret="test-app-secret")
    body = b'{"object":"whatsapp_business_account"}'
    headers = {"X-Hub-Signature-256": _sign("test-app-secret", body)}
    tampered_body = body + b"tampered"
    assert verifier.verify(raw_body=tampered_body, headers=headers) is False


def test_meta_verifier_rejects_missing_header() -> None:
    verifier = MetaCloudApiVerifier(app_secret="test-app-secret")
    assert verifier.verify(raw_body=b"{}", headers={}) is False


def test_meta_verifier_fails_fast_without_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("QUICKCITA_META_APP_SECRET", raising=False)
    with pytest.raises(SignatureVerificationConfigError):
        MetaCloudApiVerifier()


def test_twilio_verifier_is_explicitly_unimplemented() -> None:
    verifier = TwilioVerifier(auth_token="whatever")
    with pytest.raises(NotImplementedError):
        verifier.verify(raw_body=b"{}", headers={}, url="https://example.com")
