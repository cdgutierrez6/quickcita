"""Dependencias de FastAPI compartidas entre routers de `interfaces/http/`.
Un solo lugar para `get_session` evita que cada router construya su propio
engine/sessionmaker — todos usan `infrastructure.db.session.async_session_factory`."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.db.session import async_session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    async with async_session_factory() as session:
        yield session
