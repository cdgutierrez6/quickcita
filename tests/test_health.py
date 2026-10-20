"""RFC-011: `GET /health` hace un chequeo REAL de conexión a DB, no un "ok"
estático que nunca puede fallar. Este archivo prueba la rama "degraded"
(DB inalcanzable) con la propia app ya importada. La rama "ok" con DB real
se prueba en `tests/integration/test_health_integration.py`.

Antes este test dependía de que `DATABASE_URL` NO estuviera ya seteada en
el entorno (`tests/conftest.py` usa `os.environ.setdefault(...)` para
simular una DB rota). Eso es correcto en local (nada exporta `DATABASE_URL`
de antemano), pero en CI el workflow SÍ exporta `DATABASE_URL` a nivel de
job — apuntando al Postgres real del servicio, necesario para que Alembic
migre — así que `setdefault` nunca llega a aplicar su valor dummy, el
`engine` de la app se conecta de verdad, y el test fallaba esperando
"degraded" y recibiendo "ok". El fix no depende de ninguna variable de
entorno: parchea directamente `app.main.engine` (el mismo objeto que usa
la ruta `/health`) por uno que apunta a un puerto que nunca puede responder,
determinístico en cualquier entorno."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

import app.main as app_main


def test_health_reports_degraded_when_db_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken_engine = create_async_engine(
        "postgresql+asyncpg://user:pass@127.0.0.1:1/dummy",
        pool_pre_ping=True,
    )
    monkeypatch.setattr(app_main, "engine", broken_engine)

    with TestClient(app_main.app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "error"
