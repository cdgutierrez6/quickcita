"""RFC-011: `send_alert_email` nunca debe poder tumbar al caller — se
prueba explícitamente que un SMTP roto, mal configurado, o ausente nunca
propaga una excepción, y que cuando SÍ está configurado, se construye y
manda el mensaje esperado."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import infrastructure.alerting as alerting_module
from infrastructure.alerting import send_alert_email


def test_does_not_raise_when_smtp_not_configured(monkeypatch) -> None:
    monkeypatch.setattr(alerting_module.settings, "smtp_host", None)
    monkeypatch.setattr(alerting_module.settings, "alert_email_to", None)
    send_alert_email("algo falló", "detalle del error")  # no debe lanzar


def test_sends_via_smtp_when_configured(monkeypatch) -> None:
    monkeypatch.setattr(alerting_module.settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(alerting_module.settings, "smtp_port", 587)
    monkeypatch.setattr(alerting_module.settings, "smtp_user", "user")
    monkeypatch.setattr(alerting_module.settings, "smtp_password", "pass")
    monkeypatch.setattr(alerting_module.settings, "smtp_from", "alerts@quickcita.test")
    monkeypatch.setattr(alerting_module.settings, "smtp_use_tls", True)
    monkeypatch.setattr(alerting_module.settings, "alert_email_to", "cristian@example.com")

    fake_server = MagicMock()
    fake_server.__enter__ = MagicMock(return_value=fake_server)
    fake_server.__exit__ = MagicMock(return_value=False)

    with patch.object(alerting_module.smtplib, "SMTP", return_value=fake_server) as smtp_cls:
        send_alert_email("Cita falló", "appointment_id=123")

    smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=10)
    fake_server.starttls.assert_called_once()
    fake_server.login.assert_called_once_with("user", "pass")
    fake_server.send_message.assert_called_once()
    sent_message = fake_server.send_message.call_args[0][0]
    assert sent_message["To"] == "cristian@example.com"
    assert "Cita falló" in sent_message["Subject"]


def test_does_not_raise_when_smtp_connection_fails(monkeypatch) -> None:
    monkeypatch.setattr(alerting_module.settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(alerting_module.settings, "alert_email_to", "cristian@example.com")

    with patch.object(
        alerting_module.smtplib, "SMTP", side_effect=OSError("conexión rechazada")
    ):
        send_alert_email("algo falló", "detalle")  # no debe lanzar
