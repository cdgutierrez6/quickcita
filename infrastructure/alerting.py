"""RFC-011: alerta por email cuando algo pasa a `failed`/`failed_permanent`.
Canal v1 = SMTP simple (decisión de negocio #3, ya tomada — ver README):
no depende de que WhatsApp esté funcionando, porque si WhatsApp es el
problema, una alerta que dependiera de WhatsApp no llegaría nunca.

`send_alert_email` NUNCA debe poder tumbar el flujo que la llama: una
alerta es una conveniencia operativa, no una invariante de negocio. Por eso
atrapa cualquier excepción de `smtplib` y solo loguea — el caller (p. ej.
`application/booking_use_case.py` tras marcar una cita `failed`) no tiene
que envolver esta llamada en su propio try/except.

Config vía `app.config.settings` (regla de capas: este módulo no lee
`os.environ`). Si el SMTP no está configurado (`settings.smtp_host` es
`None`), la alerta se loguea y no se intenta enviar — útil para dev local
sin SMTP real, igual que `quickcita_meta_app_secret` es opcional a nivel de
`Settings`.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

logger = logging.getLogger("quickcita.alerting")


def send_alert_email(subject: str, body: str) -> None:
    """Envía una alerta operativa por SMTP. Nunca lanza: cualquier fallo
    (SMTP caído, credenciales malas, red) se loguea con `logger.error` y
    la función retorna normalmente, para que el caller no tenga que
    decidir qué hacer si la alerta misma falla."""
    if not settings.smtp_host or not settings.alert_email_to:
        logger.warning(
            "alert_email_not_configured",
            extra={"subject": subject, "smtp_host_set": bool(settings.smtp_host)},
        )
        return

    message = EmailMessage()
    message["Subject"] = f"[QuickCita] {subject}"
    message["From"] = settings.smtp_from or "alerts@quickcita.local"
    message["To"] = settings.alert_email_to
    message.set_content(body)

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
            if settings.smtp_use_tls:
                server.starttls()
            if settings.smtp_user and settings.smtp_password:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(message)
    except Exception as exc:  # noqa: BLE001 — una alerta rota no puede tumbar al caller.
        logger.error(
            "alert_email_send_failed", extra={"subject": subject, "error": str(exc)}
        )
