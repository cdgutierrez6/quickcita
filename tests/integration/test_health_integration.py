"""RFC-011: `GET /health` contra Postgres real -> `status: "ok"`. Se
monkeypatchea `app.main.engine` (el nombre ya importado dentro de ese
módulo, no `infrastructure.db.session.engine` directamente — reasignar el
atributo del módulo origen no afectaría el nombre ya vinculado en
`app.main`) para apuntar al cluster desechable de este test, en vez de al
`DATABASE_URL` dummy que usa el resto de la suite no-integración."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

import app.main as app_main_module

pytestmark = pytest.mark.integration


async def test_health_reports_ok_with_real_db(
    postgres_cluster, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_engine = create_async_engine(postgres_cluster.dsn_asyncpg)
    monkeypatch.setattr(app_main_module, "engine", real_engine)
    try:
        with TestClient(app_main_module.app) as client:
            response = client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["database"] == "ok"
    finally:
        await real_engine.dispose()
