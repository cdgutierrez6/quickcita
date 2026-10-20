"""RFC-013: `POST /webhooks/calcom/{business_id}` de punta a punta contra
Postgres real — firma HMAC real (con el secret descifrado de verdad vía
`infrastructure/crypto.py`, no mockeado), idempotencia real, y los efectos
de BOOKING_CANCELLED sobre `appointments`/`reminder_log`.

`fastapi.testclient.TestClient` es síncrono por diseño (corre el ASGI app
en su propio portal/hilo), así que llamarlo dentro de un test `async def`
(el estilo del resto de este proyecto, `asyncio_mode=auto`) es seguro: no
anida el loop de pytest-asyncio, solo bloquea la corrutina actual mientras
el portal interno de `TestClient` atiende el request.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import settings
from application.reminder_service import create_reminders_for_appointment
from infrastructure.crypto import encrypt_secret
from infrastructure.db.models import Appointment, IdempotencyKey, ReminderLog
from interfaces.http.dependencies import get_session
from interfaces.http.webhooks.calcom_webhook import router as calcom_router
from tests.integration.conftest import seed_customer

pytestmark = pytest.mark.integration

_STARTS_AT = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


def _build_app(session_factory: async_sessionmaker) -> FastAPI:
    app = FastAPI()
    app.include_router(calcom_router)

    async def _override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_get_session
    return app


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _seed_business_with_webhook_secret(
    db_conn: asyncpg.Connection, *, webhook_secret: str
) -> uuid.UUID:
    business_id = await db_conn.fetchval(
        "INSERT INTO business_profile (name) VALUES ($1) RETURNING id", f"Biz {uuid.uuid4()}"
    )
    encrypted = encrypt_secret(
        webhook_secret,
        business_id,
        "cal_com_webhook_secret_enc",
        master_key=settings.master_key_bytes,
    )
    await db_conn.execute(
        "UPDATE business_profile SET cal_com_webhook_secret_enc = $1 WHERE id = $2",
        encrypted,
        business_id,
    )
    return business_id


async def test_404_when_business_does_not_exist(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(f"/webhooks/calcom/{uuid.uuid4()}", content=b"{}")
    assert response.status_code == 404


async def test_401_when_business_has_no_webhook_secret_configured(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id = await db_conn.fetchval(
        "INSERT INTO business_profile (name) VALUES ($1) RETURNING id", f"Biz {uuid.uuid4()}"
    )
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(f"/webhooks/calcom/{business_id}", content=b"{}")
    assert response.status_code == 401


async def test_401_when_signature_is_invalid(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    business_id = await _seed_business_with_webhook_secret(db_conn, webhook_secret="real-secret")
    app = _build_app(session_factory)
    body = json.dumps({"triggerEvent": "BOOKING_CANCELLED", "payload": {"uid": "x"}}).encode()
    with TestClient(app) as client:
        response = client.post(
            f"/webhooks/calcom/{business_id}",
            content=body,
            headers={"X-Cal-Signature-256": "0" * 64},
        )
    assert response.status_code == 401


async def test_booking_cancelled_cancels_appointment_and_skips_reminders(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    secret = "whsec_test_123"
    business_id = await _seed_business_with_webhook_secret(db_conn, webhook_secret=secret)
    staff_id = await db_conn.fetchval(
        "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
        business_id,
    )
    service_id = await db_conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes) "
        "VALUES ($1, 'Servicio', 30) RETURNING id",
        business_id,
    )
    customer_id = await seed_customer(db_conn, business_id)
    booking_uid = f"calcom-{uuid.uuid4()}"
    appointment_id = await db_conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at,
             status, cal_com_booking_uid)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed', $7)
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        _STARTS_AT,
        _STARTS_AT + timedelta(minutes=30),
        booking_uid,
    )

    async with session_factory() as session:
        await create_reminders_for_appointment(
            session, appointment_id=appointment_id, business_id=business_id,
            starts_at=_STARTS_AT,
        )

    body = json.dumps(
        {"triggerEvent": "BOOKING_CANCELLED", "payload": {"uid": booking_uid}}
    ).encode()
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(
            f"/webhooks/calcom/{business_id}",
            content=body,
            headers={"X-Cal-Signature-256": _sign(secret, body)},
        )
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

    async with session_factory() as session:
        appointment = await session.get(Appointment, appointment_id)
        assert appointment.status == "cancelled"
        reminders = (
            await session.execute(
                select(ReminderLog).where(ReminderLog.appointment_id == appointment_id)
            )
        ).scalars().all()
        assert all(r.status == "skipped_cancelled" for r in reminders)


async def test_duplicate_event_is_ignored_via_idempotency(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    secret = "whsec_dup_test"
    business_id = await _seed_business_with_webhook_secret(db_conn, webhook_secret=secret)
    body = json.dumps(
        {"triggerEvent": "SOME_OTHER_EVENT", "payload": {"uid": "irrelevant-uid"}}
    ).encode()
    signature = _sign(secret, body)
    app = _build_app(session_factory)

    with TestClient(app) as client:
        first = client.post(
            f"/webhooks/calcom/{business_id}",
            content=body,
            headers={"X-Cal-Signature-256": signature},
        )
        second = client.post(
            f"/webhooks/calcom/{business_id}",
            content=body,
            headers={"X-Cal-Signature-256": signature},
        )

    assert first.json()["status"] == "ok"
    assert second.json()["status"] == "duplicate_ignored"


async def test_reminder_creation_failure_does_not_fail_the_reschedule(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    """Fix must_fix #1: si `create_reminders_for_appointment` lanza DESPUÉS
    de que `_handle_booking_rescheduled` ya comiteó el nuevo horario, el
    reschedule es un hecho consumado — el webhook debe responder 200/"ok"
    igual (nunca relanzar), y la cita debe quedar con el horario NUEVO.
    También se alerta (RFC-011)."""
    secret = "whsec_reminder_fail_test"
    business_id = await _seed_business_with_webhook_secret(db_conn, webhook_secret=secret)
    staff_id = await db_conn.fetchval(
        "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
        business_id,
    )
    service_id = await db_conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes) "
        "VALUES ($1, 'Servicio', 30) RETURNING id",
        business_id,
    )
    customer_id = await seed_customer(db_conn, business_id)
    old_booking_uid = f"calcom-{uuid.uuid4()}"
    new_booking_uid = f"calcom-{uuid.uuid4()}"
    appointment_id = await db_conn.fetchval(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at,
             status, cal_com_booking_uid)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed', $7)
        RETURNING id
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        _STARTS_AT,
        _STARTS_AT + timedelta(minutes=30),
        old_booking_uid,
    )

    new_starts_at = _STARTS_AT + timedelta(days=1)
    new_ends_at = new_starts_at + timedelta(minutes=30)
    body = json.dumps(
        {
            "triggerEvent": "BOOKING_RESCHEDULED",
            "payload": {
                "uid": new_booking_uid,
                "rescheduleUid": old_booking_uid,
                "startTime": new_starts_at.isoformat(),
                "endTime": new_ends_at.isoformat(),
            },
        }
    ).encode()

    app = _build_app(session_factory)
    with (
        patch(
            "interfaces.http.webhooks.calcom_webhook.create_reminders_for_appointment",
            side_effect=RuntimeError("fallo simulado creando recordatorios"),
        ),
        patch(
            "interfaces.http.webhooks.calcom_webhook.send_alert_email"
        ) as mock_alert,
        TestClient(app) as client,
    ):
        response = client.post(
            f"/webhooks/calcom/{business_id}",
            content=body,
            headers={"X-Cal-Signature-256": _sign(secret, body)},
        )

    # El webhook reporta éxito (no se relanza la excepción del recordatorio).
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    mock_alert.assert_called_once()
    assert "recordatorios" in mock_alert.call_args.kwargs["subject"].lower()

    async with session_factory() as session:
        appointment = await session.get(Appointment, appointment_id)
        # El reschedule SÍ se aplicó pese al fallo del recordatorio.
        assert appointment.starts_at == new_starts_at
        assert appointment.cal_com_booking_uid == new_booking_uid


async def test_failed_event_without_response_is_reprocessed_not_stuck_duplicate(
    db_conn: asyncpg.Connection, session_factory: async_sessionmaker
) -> None:
    """Fix must_fix #2: si el handler muere a mitad de camino, el claim de
    `idempotency_keys` (scope='calcom_evt') queda SIN `response` — una
    redelivery posterior del MISMO evento (lo que Cal.com hace ante un
    fallo) debe reprocesarlo, no quedar `duplicate_ignored` para siempre
    sin reparación."""
    secret = "whsec_repair_test"
    business_id = await _seed_business_with_webhook_secret(db_conn, webhook_secret=secret)
    staff_id = await db_conn.fetchval(
        "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff') RETURNING id",
        business_id,
    )
    service_id = await db_conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes) "
        "VALUES ($1, 'Servicio', 30) RETURNING id",
        business_id,
    )
    customer_id = await seed_customer(db_conn, business_id)
    booking_uid = f"calcom-{uuid.uuid4()}"
    await db_conn.execute(
        """
        INSERT INTO appointments
            (business_id, staff_id, customer_id, service_id, starts_at, ends_at,
             status, cal_com_booking_uid)
        VALUES ($1, $2, $3, $4, $5, $6, 'confirmed', $7)
        """,
        business_id,
        staff_id,
        customer_id,
        service_id,
        _STARTS_AT,
        _STARTS_AT + timedelta(minutes=30),
        booking_uid,
    )

    body = json.dumps(
        {"triggerEvent": "BOOKING_CANCELLED", "payload": {"uid": booking_uid}}
    ).encode()
    signature = _sign(secret, body)
    app = _build_app(session_factory)

    # Primera entrega: el handler muere a mitad de camino (simulado) DESPUÉS
    # de ganar el claim -> el claim queda sin `response`.
    with (
        patch(
            "interfaces.http.webhooks.calcom_webhook._handle_booking_cancelled",
            side_effect=RuntimeError("fallo simulado a mitad de camino"),
        ),
        TestClient(app, raise_server_exceptions=False) as client,
    ):
        first = client.post(
            f"/webhooks/calcom/{business_id}",
            content=body,
            headers={"X-Cal-Signature-256": signature},
        )
    assert first.status_code == 500

    idempotency_key = f"calcom_evt:{business_id}:BOOKING_CANCELLED:{booking_uid}"
    async with session_factory() as session:
        claim = await session.get(IdempotencyKey, idempotency_key)
        assert claim is not None
        assert claim.response is None  # nunca se marcó resuelto.

    # Segunda entrega (redelivery real de Cal.com, mismo evento, sin mock):
    # debe REPROCESARSE -> el handler corre de verdad y SÍ cancela la cita.
    with TestClient(app) as client:
        second = client.post(
            f"/webhooks/calcom/{business_id}",
            content=body,
            headers={"X-Cal-Signature-256": signature},
        )
    assert second.status_code == 200
    assert second.json()["status"] == "ok"  # no "duplicate_ignored"

    async with session_factory() as session:
        claim = await session.get(IdempotencyKey, idempotency_key)
        assert claim.response == {"status": "ok"}  # ahora sí resuelto.

    # Tercera entrega: ahora SÍ es un duplicado real (ya resuelto con éxito).
    with TestClient(app) as client:
        third = client.post(
            f"/webhooks/calcom/{business_id}",
            content=body,
            headers={"X-Cal-Signature-256": signature},
        )
    assert third.json()["status"] == "duplicate_ignored"
