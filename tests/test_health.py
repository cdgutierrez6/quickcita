"""RFC-011: `GET /health` hace un chequeo REAL de conexión a DB, no un "ok"
estático que nunca puede fallar. Este archivo prueba la rama "degraded"
(DB inalcanzable, que es justo el estado de `DATABASE_URL` dummy que trae
`tests/conftest.py`) con la propia app ya importada. La rama "ok" con DB
real se prueba en `tests/integration/test_health_integration.py`."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_health_reports_degraded_when_db_is_unreachable() -> None:
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "error"
