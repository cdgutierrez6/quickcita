"""Puerto de agendamiento externo (RFC-003). SOLO el `Protocol` vive aquí —
la implementación real contra Cal.com v2 vive en
`infrastructure/calcom/calcom_client.py` (mismo patrón de capas que
`application/ports/signature_verifier.py` / `infrastructure/webhook_signature.py`:
ver el docstring de ese puerto para la justificación completa).

Los value objects (`TimeSlot`, `DateRange`, `BookingResult`) se definen en
`domain/value_objects.py`, no aquí — son conceptos de negocio reusables por
cualquier capa, no parte del contrato del puerto en sí.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable
from uuid import UUID

from domain.value_objects import BookingResult, DateRange, TimeSlot


@runtime_checkable
class BookingProvider(Protocol):
    """Contrato para crear/consultar/cancelar citas contra un proveedor de
    agendamiento externo (Cal.com v2 es el único adaptador real hoy; el
    `Protocol` no asume nada específico de Cal.com)."""

    async def list_slots(
        self, service_id: UUID, staff_id: UUID, date_range: DateRange
    ) -> list[TimeSlot]:
        """Horarios disponibles para ESE servicio y ESE staff dentro del
        rango. Lista vacía si no hay nada disponible — nunca `None`."""
        ...

    async def create_booking(
        self,
        service_id: UUID,
        staff_id: UUID,
        slot: TimeSlot,
        customer_name: str,
        customer_phone: str,
        metadata: dict,
    ) -> BookingResult:
        """Crea la reserva en el proveedor externo. `metadata` es la bolsa
        que `application/booking_use_case.py` usa para poder encontrar esta
        reserva más tarde vía `find_booking_by_metadata` (reconciliación,
        RFC-008b) — el adaptador debe reenviarla al proveedor tal cual la
        recibe, sin reinterpretarla."""
        ...

    async def cancel_booking(self, booking_uid: str) -> None:
        """Cancela una reserva ya existente en el proveedor externo,
        identificada por el id opaco que el propio proveedor asignó
        (`BookingResult.booking_uid`)."""
        ...

    async def find_booking_by_metadata(self, metadata_filter: dict) -> BookingResult | None:
        """Busca una reserva por un subconjunto de su `metadata` (p. ej.
        `{"idempotency_key": "..."}`). Usado por el cron de reconciliación
        (RFC-008b, el scheduler todavía no existe — ver
        `application/reconciliation_service.py`) para saber si Cal.com SÍ
        llegó a crear la reserva aunque el proceso muriera antes de cerrar
        la transacción local. `None` si no se encontró ninguna coincidencia."""
        ...
