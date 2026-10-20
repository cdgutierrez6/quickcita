"""RFC-013: `POST /webhooks/calcom/{business_id}` — recibe eventos de
Cal.com (BOOKING_CANCELLED, BOOKING_RESCHEDULED) y sincroniza
`appointments`/`reminder_log`.

⚠️ El shape exacto del payload de Cal.com v2 (`triggerEvent`, el nombre del
campo con el uid de la reserva, cómo se representa un reschedule) NO está
confirmado contra una cuenta real (mismo bloqueador que
`infrastructure/calcom/calcom_client.py`). El parseo es defensivo
(`_event_type`/`_booking_uid`/`_old_booking_uid` prueban varios nombres de
campo razonables) y están documentados como el primer punto a revisar si
Cal.com manda algo distinto en producción.

Orden de verificación, ya decidido: 404 genérico si `business_id` no existe
(no hay nada que decirle a quien no conoce un negocio nuestro, ni siquiera
que "existe pero la firma falló"), 401 si la firma es inválida ANTES de
tocar cualquier dato de negocio. La idempotencia (`idempotency_keys`,
`scope='calcom_evt'`) evita reprocesar el mismo evento si Cal.com reintenta
la entrega del webhook (reintentos de webhook son estándar en cualquier BSP).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from application.reminder_service import (
    create_reminders_for_appointment,
    skip_pending_reminders_for_appointment,
)
from infrastructure.calcom.calcom_webhook_signature import CalComWebhookVerifier
from infrastructure.crypto import SecretDecryptionError, decrypt_secret
from infrastructure.db.models import Appointment, BusinessProfile, IdempotencyKey, WebhookEventLog
from interfaces.http.dependencies import get_session

logger = logging.getLogger("quickcita.webhooks.calcom")

router = APIRouter(prefix="/webhooks/calcom", tags=["webhooks"])


def _event_type(payload: dict[str, Any]) -> str | None:
    return payload.get("triggerEvent") or payload.get("type")


def _event_payload(payload: dict[str, Any]) -> dict[str, Any]:
    nested = payload.get("payload")
    return nested if isinstance(nested, dict) else payload


def _booking_uid(event_payload: dict[str, Any]) -> str | None:
    return event_payload.get("uid") or event_payload.get("bookingUid") or event_payload.get("id")


def _old_booking_uid(event_payload: dict[str, Any]) -> str | None:
    """En un reschedule, Cal.com suele referenciar la reserva ANTERIOR por
    un campo separado (se asume `rescheduleUid`, no confirmado)."""
    return event_payload.get("rescheduleUid")


def _parse_times(event_payload: dict[str, Any]) -> tuple[datetime, datetime] | None:
    start_raw = event_payload.get("startTime") or event_payload.get("start")
    end_raw = event_payload.get("endTime") or event_payload.get("end")
    if not start_raw or not end_raw:
        return None
    return (
        datetime.fromisoformat(str(start_raw).replace("Z", "+00:00")),
        datetime.fromisoformat(str(end_raw).replace("Z", "+00:00")),
    )


async def _find_appointment_by_booking_uid(
    session: AsyncSession, business_id: UUID, booking_uid: str
) -> Appointment | None:
    result = await session.execute(
        select(Appointment).where(
            Appointment.business_id == business_id,
            Appointment.cal_com_booking_uid == booking_uid,
        )
    )
    return result.scalar_one_or_none()


async def _handle_booking_cancelled(
    session: AsyncSession, business_id: UUID, event_payload: dict[str, Any]
) -> None:
    booking_uid = _booking_uid(event_payload)
    if not booking_uid:
        logger.warning("calcom_webhook_cancelled_sin_uid", extra={"business_id": str(business_id)})
        return
    appointment = await _find_appointment_by_booking_uid(session, business_id, booking_uid)
    if appointment is None:
        logger.warning(
            "calcom_webhook_cancelled_appointment_no_encontrada",
            extra={"business_id": str(business_id), "booking_uid": booking_uid},
        )
        return

    await session.execute(
        Appointment.__table__.update()
        .where(Appointment.id == appointment.id)
        .values(status="cancelled", updated_at=datetime.now(timezone.utc))
    )
    await skip_pending_reminders_for_appointment(session, appointment.id)
    await session.commit()


async def _handle_booking_rescheduled(
    session: AsyncSession, business_id: UUID, event_payload: dict[str, Any]
) -> None:
    new_booking_uid = _booking_uid(event_payload)
    old_booking_uid = _old_booking_uid(event_payload) or new_booking_uid
    times = _parse_times(event_payload)
    if not old_booking_uid or times is None:
        logger.warning(
            "calcom_webhook_rescheduled_payload_incompleto",
            extra={"business_id": str(business_id)},
        )
        return

    appointment = await _find_appointment_by_booking_uid(session, business_id, old_booking_uid)
    if appointment is None:
        logger.warning(
            "calcom_webhook_rescheduled_appointment_no_encontrada",
            extra={"business_id": str(business_id), "booking_uid": old_booking_uid},
        )
        return

    starts_at, ends_at = times
    await session.execute(
        Appointment.__table__.update()
        .where(Appointment.id == appointment.id)
        .values(
            starts_at=starts_at,
            ends_at=ends_at,
            cal_com_booking_uid=new_booking_uid or appointment.cal_com_booking_uid,
            updated_at=datetime.now(timezone.utc),
        )
    )

    await skip_pending_reminders_for_appointment(session, appointment.id)
    await session.commit()

    await create_reminders_for_appointment(
        session,
        appointment_id=appointment.id,
        business_id=business_id,
        starts_at=starts_at,
    )


@router.post("/{business_id}")
async def handle_calcom_webhook(
    business_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, str]:
    raw_body = await request.body()

    business = await session.get(BusinessProfile, business_id)
    if business is None:
        # 404 genérico — no se distingue "no existe" de "existe pero no
        # es tuyo", ver docstring del módulo.
        raise HTTPException(status_code=404, detail="not_found")

    if not business.cal_com_webhook_secret_enc:
        raise HTTPException(status_code=401, detail="invalid_signature")

    try:
        secret = decrypt_secret(
            business.cal_com_webhook_secret_enc,
            business_id,
            "cal_com_webhook_secret_enc",
            master_key=settings.master_key_bytes,
        )
    except SecretDecryptionError:
        raise HTTPException(status_code=401, detail="invalid_signature") from None

    verifier = CalComWebhookVerifier(secret)
    if not verifier.verify(raw_body=raw_body, headers=dict(request.headers)):
        raise HTTPException(status_code=401, detail="invalid_signature")

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="invalid_payload") from None

    event_type = _event_type(payload) or "unknown"
    event_payload = _event_payload(payload)
    event_uid = _booking_uid(event_payload) or "no_uid"
    idempotency_key = f"calcom_evt:{business_id}:{event_type}:{event_uid}"

    claim = await session.execute(
        pg_insert(IdempotencyKey)
        .values(key=idempotency_key, scope="calcom_evt")
        .on_conflict_do_nothing(index_elements=["key"])
        .returning(IdempotencyKey.key)
    )
    await session.commit()
    if claim.first() is None:
        return {"status": "duplicate_ignored"}

    session.add(
        WebhookEventLog(
            business_id=business_id,
            provider="cal_com",
            idempotency_key=idempotency_key,
            raw_payload=payload,
            signature_valid=True,
        )
    )
    await session.commit()

    if event_type == "BOOKING_CANCELLED":
        await _handle_booking_cancelled(session, business_id, event_payload)
    elif event_type == "BOOKING_RESCHEDULED":
        await _handle_booking_rescheduled(session, business_id, event_payload)
    else:
        logger.info(
            "calcom_webhook_evento_sin_manejar",
            extra={"business_id": str(business_id), "event_type": event_type},
        )

    return {"status": "ok"}
