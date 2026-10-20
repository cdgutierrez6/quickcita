"""Value objects del dominio de agendamiento — usados por el puerto
`application/ports/booking_provider.py` (que solo define el `Protocol`) y por
`domain/conversation.py` (máquina de estados pura).

Viven en `domain/`, no en el puerto: son conceptos de negocio (un horario, un
rango de fechas, el resultado de una reserva), no el contrato de acceso a un
proveedor externo. El puerto los importa; no los define, para que cualquier
otro adaptador futuro (no solo Cal.com) los reuse sin acoplarse a
`application/ports/booking_provider.py`.

Todos son `frozen=True`: un `TimeSlot`/`DateRange`/`BookingResult` no cambia
una vez construido — si algo necesita "otro" slot o "otro" rango, construye
una instancia nueva (consistente con `domain/conversation.py`, que también es
puro y nunca muta sus argumentos).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class DateRange:
    """Rango [start, end) usado para pedir disponibilidad a un
    `BookingProvider`. `end` debe ser estrictamente posterior a `start` — se
    valida en la construcción para que un rango inválido nunca llegue a
    cruzar la frontera hacia `infrastructure/calcom/calcom_client.py`."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError(
                f"DateRange inválido: end ({self.end}) debe ser posterior a "
                f"start ({self.start})."
            )


@dataclass(frozen=True, slots=True)
class TimeSlot:
    """Un horario concreto, disponible o ya elegido, para UN staff concreto.

    `staff_id` viaja con el slot (no solo en el `context` de la conversación)
    porque `BookingProvider.list_slots` puede, en el futuro, devolver slots de
    más de un staff elegible para el mismo servicio — cada slot debe poder
    identificar a qué staff pertenece sin depender de contexto externo."""

    staff_id: UUID
    starts_at: datetime
    ends_at: datetime

    def __post_init__(self) -> None:
        if self.ends_at <= self.starts_at:
            raise ValueError(
                f"TimeSlot inválido: ends_at ({self.ends_at}) debe ser "
                f"posterior a starts_at ({self.starts_at})."
            )


@dataclass(frozen=True, slots=True)
class BookingResult:
    """Resultado de crear/consultar una reserva contra un `BookingProvider`.

    `metadata` es la misma bolsa que viaja en
    `BookingProvider.create_booking(..., metadata=...)` — se devuelve de
    vuelta porque `find_booking_by_metadata` (usado por el cron de
    reconciliación, RFC-008b) necesita poder leer `idempotency_key` del
    resultado sin tener que volver a consultar el proveedor."""

    booking_uid: str
    status: str
    starts_at: datetime
    ends_at: datetime
    metadata: dict = field(default_factory=dict)
