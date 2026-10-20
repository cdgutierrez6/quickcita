"""RFC-005: `GET`/`POST /webhooks/whatsapp` de punta a punta contra
Postgres real. Solo recepción — ver docstring de
`interfaces/http/webhooks/whatsapp_webhook.py` para por qué SIEMPRE
responde 200 en el POST, incluso con firma inválida."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.config as config_module
from infrastructure.db.models import WebhookEventLog
from interfaces.http.dependencies import get_session
from interfaces.http.webhooks.whatsapp_webhook import router as whatsapp_router

pytestmark = pytest.mark.integration


def _build_app(session_factory: async_sessionmaker) -> FastAPI:
    app = FastAPI()
    app.include_router(whatsapp_router)

    async def _override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_get_session
    return app


def _meta_payload(display_phone_number: str) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "entry-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": display_phone_number,
                                "phone_number_id": "phone-id-1",
                            },
                        },
                    }
                ],
            }
        ],
    }


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_get_verification_accepts_matching_token(
    session_factory: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        config_module.settings, "quickcita_meta_webhook_verify_token", "my-verify-token"
    )
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "my-verify-token",
                "hub.challenge": "challenge-123",
            },
        )
    assert response.status_code == 200
    assert response.text == "challenge-123"


def test_get_verification_rejects_wrong_token(
    session_factory: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        config_module.settings, "quickcita_meta_webhook_verify_token", "my-verify-token"
    )
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong-token",
                "hub.challenge": "challenge-123",
            },
        )
    assert response.status_code == 403


async def test_post_with_valid_signature_and_known_business_persists_event(
    db_conn: asyncpg.Connection,
    session_factory: async_sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config_module.settings, "quickcita_meta_app_secret", "meta-app-secret")

    business_id = await db_conn.fetchval(
        "INSERT INTO business_profile (name, whatsapp_phone_number) VALUES ($1, $2) "
        "RETURNING id",
        f"Biz {uuid.uuid4()}",
        "+573000000099",
    )

    body = json.dumps(_meta_payload("+573000000099")).encode()
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(
            "/webhooks/whatsapp",
            content=body,
            headers={"X-Hub-Signature-256": _sign("meta-app-secret", body)},
        )
    assert response.status_code == 200
    assert response.json() == {"status": "received"}

    async with session_factory() as session:
        logged = (
            await session.execute(
                select(WebhookEventLog).where(WebhookEventLog.business_id == business_id)
            )
        ).scalar_one()
        assert logged.signature_valid is True
        assert logged.provider == "whatsapp"


async def test_post_with_invalid_signature_still_returns_200_but_persists_nothing(
    db_conn: asyncpg.Connection,
    session_factory: async_sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config_module.settings, "quickcita_meta_app_secret", "meta-app-secret")

    business_id = await db_conn.fetchval(
        "INSERT INTO business_profile (name, whatsapp_phone_number) VALUES ($1, $2) "
        "RETURNING id",
        f"Biz {uuid.uuid4()}",
        "+573000000088",
    )
    body = json.dumps(_meta_payload("+573000000088")).encode()
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(
            "/webhooks/whatsapp",
            content=body,
            headers={"X-Hub-Signature-256": "sha256=" + "0" * 64},
        )
    assert response.status_code == 200  # Meta exige 200 incluso ante firma inválida.

    async with session_factory() as session:
        count = (
            await session.execute(
                select(WebhookEventLog).where(WebhookEventLog.business_id == business_id)
            )
        ).scalars().all()
        assert count == []
