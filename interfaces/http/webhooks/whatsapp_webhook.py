"""RFC-005: SOLO recepción del webhook de WhatsApp (Meta Cloud API). El
envío real (RFC-006) y el despacho a la máquina de estados de
`domain/conversation.py` (RFC-007) siguen BLOQUEADOS — ver el comentario
explícito al final de `receive_webhook` de dónde se conecta eso.

`GET /webhooks/whatsapp`: challenge de verificación de Meta
(`hub.mode`/`hub.verify_token`/`hub.challenge`) — se responde el
`hub.challenge` tal cual si el modo es `subscribe` y el token coincide con
`settings.quickcita_meta_webhook_verify_token` (comparación en tiempo
constante, mismo criterio que cualquier verificación de secreto).

`POST /webhooks/whatsapp`: valida `X-Hub-Signature-256` con
`MetaCloudApiVerifier` (ya existe, `infrastructure/webhook_signature.py`) y
responde **200 siempre** — incluso con firma inválida. No es un descuido:
Meta trata los webhooks que no responden 200 rápido como fallidos y puede
deshabilitar el callback tras fallos repetidos; la decisión de qué hacer
con un payload de firma inválida es "no persistirlo/no procesarlo", no
"dejar que Meta reintente indefinidamente" (a diferencia de
`interfaces/http/webhooks/calcom_webhook.py`, donde RFC-013 pidió
explícitamente 401 ante firma inválida — cada RFC decidió su propio
contrato, no se generalizó uno sobre el otro).
"""

from __future__ import annotations

import hmac
import json
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from infrastructure.db.models import BusinessProfile, WebhookEventLog
from infrastructure.webhook_signature import MetaCloudApiVerifier
from interfaces.http.dependencies import get_session

logger = logging.getLogger("quickcita.webhooks.whatsapp")

router = APIRouter(prefix="/webhooks/whatsapp", tags=["webhooks"])


@router.get("")
async def verify_webhook(request: Request) -> PlainTextResponse:
    params = request.query_params
    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge", "")

    expected_token = settings.quickcita_meta_webhook_verify_token
    if (
        mode == "subscribe"
        and expected_token
        and token is not None
        and hmac.compare_digest(token, expected_token)
    ):
        return PlainTextResponse(content=challenge)

    raise HTTPException(status_code=403, detail="verification_failed")


def _display_phone_number(payload: dict[str, Any]) -> str | None:
    """Extrae `entry[0].changes[0].value.metadata.display_phone_number` del
    shape estándar de webhook de Meta Cloud API — es el único dato del
    payload que este módulo necesita leer, para saber a QUÉ `business_id`
    corresponde (Meta usa un único callback URL para todos los negocios
    suscritos a la app — modelo Tech Provider, ver RFC-012)."""
    try:
        entry = payload["entry"][0]
        change = entry["changes"][0]
        return change["value"]["metadata"]["display_phone_number"]
    except (KeyError, IndexError, TypeError):
        return None


async def _resolve_business_id(
    session: AsyncSession, display_phone_number: str | None
) -> UUID | None:
    if not display_phone_number:
        return None
    result = await session.execute(
        select(BusinessProfile.id).where(
            BusinessProfile.whatsapp_phone_number == display_phone_number
        )
    )
    return result.scalar_one_or_none()


@router.post("")
async def receive_webhook(
    request: Request, session: AsyncSession = Depends(get_session)
) -> dict[str, str]:
    raw_body = await request.body()

    verifier = MetaCloudApiVerifier(settings.quickcita_meta_app_secret)
    signature_valid = verifier.verify(raw_body=raw_body, headers=dict(request.headers))

    try:
        payload: dict[str, Any] = json.loads(raw_body)
    except json.JSONDecodeError:
        payload = {}

    business_id = (
        await _resolve_business_id(session, _display_phone_number(payload))
        if signature_valid
        else None
    )

    if business_id is not None:
        session.add(
            WebhookEventLog(
                business_id=business_id,
                provider="whatsapp",
                raw_payload=payload,
                signature_valid=signature_valid,
            )
        )
        await session.commit()
    else:
        # Firma inválida, o firma válida pero no se pudo resolver a qué
        # business_id pertenece (número no configurado todavía) —
        # webhook_events_log.business_id es NOT NULL (FK), así que no hay
        # fila posible sin un business real; se deja constancia solo en el
        # log de aplicación.
        logger.warning(
            "whatsapp_webhook_no_persistido",
            extra={"signature_valid": signature_valid},
        )

    # ------------------------------------------------------------------ #
    # PUNTO DE CONEXIÓN FUTURO (RFC-006/007, BLOQUEADOS):
    # Aquí es donde, cuando el envío real deje de estar bloqueado, se
    # parsearía el botón/texto del mensaje entrante, se resolvería el
    # ConversationState del customer (infrastructure/db/models.py) y se
    # llamaría a domain.conversation.transition(...) + se interpretarían
    # sus Effect contra BookingProvider/MessagingProvider. Deliberadamente
    # NO implementado en esta tarea.
    # ------------------------------------------------------------------ #

    return {"status": "received"}
