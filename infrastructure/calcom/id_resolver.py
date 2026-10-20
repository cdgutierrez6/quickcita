"""Implementación por defecto de `CalComIdResolver` (ver
`infrastructure/calcom/calcom_client.py`) contra la base de datos real de
QuickCita: lee `services.cal_com_event_type_id`/`duration_minutes`, las
columnas que ya existen en el schema (`migrations/versions/0001_initial.py`)
para justo este propósito.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from domain.errors import CalComError
from infrastructure.calcom.calcom_client import CalComServiceMapping
from infrastructure.db.models import Service


class SqlAlchemyCalComIdResolver:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def resolve_service(self, service_id: UUID) -> CalComServiceMapping:
        async with self._session_factory() as session:
            service = await session.get(Service, service_id)
            if service is None:
                raise CalComError(f"service_id={service_id} no existe.")
            if not service.cal_com_event_type_id:
                raise CalComError(
                    f"service_id={service_id} ('{service.name}') no tiene "
                    "cal_com_event_type_id configurado — no se puede agendar "
                    "contra Cal.com hasta que se asocie el event type."
                )
            return CalComServiceMapping(
                event_type_id=service.cal_com_event_type_id,
                duration_minutes=service.duration_minutes,
            )
