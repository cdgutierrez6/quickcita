"""Hardening (flujo de "olvidé mi contraseña"): email TRANSACCIONAL al
USUARIO final que pidió el reset — distinto de
`infrastructure/alerting.py` (alerta OPERATIVA a Cristian sobre un fallo
del sistema, destinatario FIJO `settings.alert_email_to`). Este módulo
manda al email QUE EL USUARIO pidió (`to_email`, parámetro, nunca un
destinatario fijo), así que es un módulo nuevo en vez de una función más
en `alerting.py`: la audiencia y el contrato de "quién lo recibe" son
conceptualmente distintos, aunque ambos reusan la MISMA configuración SMTP
de `app.config.settings` (smtp_host/port/user/password/use_tls/from) — una
sola fuente de verdad para la CONFIGURACIÓN SMTP, aunque cada módulo tenga
su propio envío porque sus destinatarios/plantillas no tienen relación
entre sí (no se extrae un helper compartido de envío con
`infrastructure/alerting.py`: ese módulo ya está probado y en producción,
tocarlo para un extract-method que no agrega valor real sería riesgo sin
beneficio — ver REGLA #6.0 del usuario, "preferir añadir sobre quitar").

A diferencia de `send_alert_email` (que NUNCA lanza — una alerta rota no
debe tumbar el flujo que la dispara), `send_password_reset_email` SÍ lanza
`EmailSendError` si el SMTP falla: el caller
(`application/auth_service.py::request_password_reset`) decide qué hacer
con ese fallo, y la decisión ya tomada ahí es la misma que para un email
inexistente — el endpoint SIEMPRE responde 202 genérico sin importar si
el envío de SMTP tuvo éxito, así que ese caller atrapa `EmailSendError`,
solo loguea, y nunca la propaga al cliente HTTP.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

logger = logging.getLogger("quickcita.email")


class EmailSendError(Exception):
    """El envío SMTP del email de reset falló (SMTP no configurado,
    credenciales malas, red, lo que sea) — ver docstring del módulo para
    por qué esto SÍ se propaga (a diferencia de `infrastructure/alerting.py`)."""


def send_password_reset_email(*, to_email: str, reset_link: str) -> None:
    """Manda el email con el link de reset. Lanza `EmailSendError` si no
    se pudo enviar (SMTP no configurado o falló) — el caller decide qué
    hacer, nunca debe propagarse tal cual al cliente HTTP (ver docstring
    del módulo)."""
    if not settings.smtp_host:
        logger.warning("password_reset_email_not_configured", extra={"to": to_email})
        raise EmailSendError("SMTP no configurado (settings.smtp_host es None)")

    message = EmailMessage()
    message["Subject"] = "Restablece tu contraseña — QuickCita"
    message["From"] = settings.smtp_from or "no-reply@quickcita.local"
    message["To"] = to_email
    message.set_content(
        "Recibimos una solicitud para restablecer tu contraseña del panel "
        "de QuickCita.\n\n"
        f"Para continuar, abre este enlace (válido por 1 hora):\n{reset_link}\n\n"
        "Si no fuiste tú quien la pidió, puedes ignorar este correo — tu "
        "contraseña actual sigue siendo válida y no se hizo ningún cambio."
    )

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
            if settings.smtp_use_tls:
                server.starttls()
            if settings.smtp_user and settings.smtp_password:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(message)
    except Exception as exc:  # noqa: BLE001 — se re-levanta tipado; el detalle real va al log.
        logger.error(
            "password_reset_email_send_failed", extra={"to": to_email, "error": str(exc)}
        )
        raise EmailSendError(str(exc)) from exc
