"""FastAPI app factory — v1 mínima: solo healthcheck.

Topología de procesos (decisión de negocio #1, ya tomada): el cron de
reconciliación y el worker de recordatorios corren en el MISMO proceso que
esta API para v1 (greenfield, bajo volumen). Ese scheduler se añade en una
iteración posterior de este archivo (p. ej. con un lifespan de FastAPI que
arranque un task en background) — no se improvisa aquí todavía.
"""

from __future__ import annotations

from fastapi import FastAPI

# Importar settings aquí dispara el fail-fast de configuración (incluyendo
# QUICKCITA_MASTER_KEY) en el momento en que se crea la app, no en el primer
# request.
from app.config import settings


def create_app() -> FastAPI:
    app = FastAPI(
        title="QuickCita API",
        version="0.1.0",
    )

    @app.get("/health", tags=["infra"])
    async def health() -> dict[str, str]:
        """Liveness check. Deliberadamente no toca la base de datos: eso es
        trabajo de un /ready separado cuando exista (todavía no, v1 mínima)."""
        return {"status": "ok", "environment": settings.environment}

    return app


app = create_app()
