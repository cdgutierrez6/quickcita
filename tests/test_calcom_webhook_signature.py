"""RFC-013: `CalComWebhookVerifier` — mismo patrón de test que
`tests/test_webhook_signature.py` (Meta/Twilio), pero con el formato de
Cal.com: hex digest plano en `X-Cal-Signature-256`, sin prefijo `sha256=`.
"""

from __future__ import annotations

import hashlib
import hmac

import pytest

from application.ports.signature_verifier import SignatureVerificationConfigError
from infrastructure.calcom.calcom_webhook_signature import CalComWebhookVerifier


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_accepts_valid_signature() -> None:
    verifier = CalComWebhookVerifier(webhook_secret="per-business-secret")
    body = b'{"triggerEvent":"BOOKING_CANCELLED"}'
    headers = {"X-Cal-Signature-256": _sign("per-business-secret", body)}
    assert verifier.verify(raw_body=body, headers=headers) is True


def test_rejects_tampered_body() -> None:
    verifier = CalComWebhookVerifier(webhook_secret="per-business-secret")
    body = b'{"triggerEvent":"BOOKING_CANCELLED"}'
    headers = {"X-Cal-Signature-256": _sign("per-business-secret", body)}
    assert verifier.verify(raw_body=body + b"tampered", headers=headers) is False


def test_rejects_missing_header() -> None:
    verifier = CalComWebhookVerifier(webhook_secret="per-business-secret")
    assert verifier.verify(raw_body=b"{}", headers={}) is False


def test_header_lookup_is_case_insensitive() -> None:
    verifier = CalComWebhookVerifier(webhook_secret="per-business-secret")
    body = b"{}"
    headers = {"x-cal-signature-256": _sign("per-business-secret", body)}
    assert verifier.verify(raw_body=body, headers=headers) is True


def test_fails_fast_without_secret() -> None:
    with pytest.raises(SignatureVerificationConfigError):
        CalComWebhookVerifier(webhook_secret=None)
    with pytest.raises(SignatureVerificationConfigError):
        CalComWebhookVerifier(webhook_secret="")


def test_different_business_secret_rejects_signature_from_another_business() -> None:
    """El secret es POR NEGOCIO (decisión F) — una firma válida para el
    secret del negocio A nunca debe validar contra el secret del B."""
    body = b'{"triggerEvent":"BOOKING_RESCHEDULED"}'
    signature_for_business_a = _sign("secret-business-a", body)
    verifier_for_business_b = CalComWebhookVerifier(webhook_secret="secret-business-b")
    headers = {"X-Cal-Signature-256": signature_for_business_a}
    assert verifier_for_business_b.verify(raw_body=body, headers=headers) is False
