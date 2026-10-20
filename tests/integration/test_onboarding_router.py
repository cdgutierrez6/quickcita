"""RFC-010: `POST /internal/v1/businesses` contra Postgres real —
protección por `X-Internal-Api-Key`, creación real de
`business_profile`+`admin_user` con password hasheado (argon2id, se
verifica con la propia librería, no solo "no quedó en texto plano"), y el
409 por email duplicado (case-insensitive, mismo índice que
`tests/integration/test_db_invariants.py::TestAdminUserEmailCaseInsensitiveUniqueness`).
"""

from __future__ import annotations

import uuid

import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.config as config_module
from infrastructure.db.models import AdminUser, BusinessProfile
from interfaces.http.dependencies import get_session
from interfaces.http.internal.onboarding_router import router as onboarding_router

pytestmark = pytest.mark.integration

_INTERNAL_KEY = "test-internal-api-key"


def _build_app(session_factory: async_sessionmaker) -> FastAPI:
    app = FastAPI()
    app.include_router(onboarding_router)

    async def _override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_get_session
    return app


def _valid_payload(email: str) -> dict:
    return {
        "business_name": "Peluquería La 80",
        "timezone": "America/Bogota",
        "admin_email": email,
        "admin_password": "contraseña-super-segura-123",
    }


def test_rejects_without_api_key(
    session_factory: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_module.settings, "quickcita_internal_api_key", _INTERNAL_KEY)
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(
            "/internal/v1/businesses", json=_valid_payload(f"owner-{uuid.uuid4()}@example.com")
        )
    assert response.status_code == 401


def test_rejects_wrong_api_key(
    session_factory: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_module.settings, "quickcita_internal_api_key", _INTERNAL_KEY)
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(
            "/internal/v1/businesses",
            json=_valid_payload(f"owner-{uuid.uuid4()}@example.com"),
            headers={"X-Internal-Api-Key": "wrong-key"},
        )
    assert response.status_code == 401


async def test_creates_business_and_admin_with_hashed_password(
    session_factory: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_module.settings, "quickcita_internal_api_key", _INTERNAL_KEY)
    email = f"owner-{uuid.uuid4()}@example.com"
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(
            "/internal/v1/businesses",
            json=_valid_payload(email),
            headers={"X-Internal-Api-Key": _INTERNAL_KEY},
        )
    assert response.status_code == 201
    body = response.json()

    async with session_factory() as session:
        business = await session.get(BusinessProfile, uuid.UUID(body["business_id"]))
        assert business is not None
        assert business.name == "Peluquería La 80"

        admin = await session.get(AdminUser, uuid.UUID(body["admin_user_id"]))
        assert admin is not None
        assert admin.email == email
        assert admin.role == "owner"
        assert admin.password_hash != "contraseña-super-segura-123"
        # argon2id de verdad — no "no está en texto plano", sino que la
        # propia librería lo valida como un hash suyo bien formado.
        PasswordHasher().verify(admin.password_hash, "contraseña-super-segura-123")


async def test_duplicate_email_case_insensitive_returns_409(
    session_factory: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_module.settings, "quickcita_internal_api_key", _INTERNAL_KEY)
    local_part = uuid.uuid4().hex[:12]
    app = _build_app(session_factory)
    with TestClient(app) as client:
        first = client.post(
            "/internal/v1/businesses",
            json=_valid_payload(f"Owner-{local_part}@Example.com"),
            headers={"X-Internal-Api-Key": _INTERNAL_KEY},
        )
        assert first.status_code == 201

        second = client.post(
            "/internal/v1/businesses",
            json=_valid_payload(f"owner-{local_part}@example.com"),
            headers={"X-Internal-Api-Key": _INTERNAL_KEY},
        )
    assert second.status_code == 409


def test_rejects_short_password(
    session_factory: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_module.settings, "quickcita_internal_api_key", _INTERNAL_KEY)
    payload = _valid_payload(f"owner-{uuid.uuid4()}@example.com")
    payload["admin_password"] = "short"
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(
            "/internal/v1/businesses",
            json=payload,
            headers={"X-Internal-Api-Key": _INTERNAL_KEY},
        )
    assert response.status_code == 422


def test_rejects_malformed_email(
    session_factory: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_module.settings, "quickcita_internal_api_key", _INTERNAL_KEY)
    payload = _valid_payload("not-an-email")
    app = _build_app(session_factory)
    with TestClient(app) as client:
        response = client.post(
            "/internal/v1/businesses",
            json=payload,
            headers={"X-Internal-Api-Key": _INTERNAL_KEY},
        )
    assert response.status_code == 422
