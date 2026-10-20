"""Único punto de la app que construye el engine/sessionmaker async de
SQLAlchemy para tráfico real (producción/desarrollo). Lee `app.config.settings`
(no `os.environ` — regla de capas, ver docstring de `app/config.py`).

`tests/integration/conftest.py` NO importa este módulo: construye su propio
engine apuntando al cluster Postgres desechable de cada test de sesión. Este
módulo es exclusivamente para `app/main.py` y los casos de uso reales.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

engine = create_async_engine(settings.database_url, pool_pre_ping=True)

async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine, expire_on_commit=False
)
