"""Fakes en memoria de los puertos `BookingProvider`/`MessagingProvider` —
usados tanto por `tests/test_conversation.py` (para derivar `GuardsData` de
forma realista en vez de inventar booleans sueltos) como por los tests de
`application/` (`tests/test_booking_use_case.py`,
`tests/test_reminder_service.py`, etc.), tal como pide la tarea: un solo
lugar, reusado por ambos niveles de test.

No son mocks de una librería (`unittest.mock`): implementan el `Protocol`
completo con estado real en memoria, así que un test puede encadenar
"seedear slots -> crear booking -> verificar que el slot ya no aparece" sin
tener que programar cada `return_value` a mano.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID, uuid4

from domain.errors import CalComError
from domain.value_objects import BookingResult, DateRange, TimeSlot


@dataclass
class FakeBookingProvider:
    """`BookingProvider` en memoria. `slots_by_key[(service_id, staff_id)]`
    es la disponibilidad "servida" por `list_slots`. `fail_create_booking`
    permite simular que Cal.com no respondió (para probar el manejo de
    `ExternalProviderError` en `application/booking_use_case.py`)."""

    slots_by_key: dict[tuple[UUID, UUID], list[TimeSlot]] = field(default_factory=dict)
    bookings: dict[str, BookingResult] = field(default_factory=dict)
    cancelled_booking_uids: list[str] = field(default_factory=list)
    fail_create_booking: bool = False
    create_booking_calls: list[dict] = field(default_factory=list)

    def seed_slots(self, service_id: UUID, staff_id: UUID, slots: list[TimeSlot]) -> None:
        self.slots_by_key[(service_id, staff_id)] = list(slots)

    async def list_slots(
        self, service_id: UUID, staff_id: UUID, date_range: DateRange
    ) -> list[TimeSlot]:
        candidates = self.slots_by_key.get((service_id, staff_id), [])
        return [
            slot
            for slot in candidates
            if date_range.start <= slot.starts_at < date_range.end
        ]

    async def create_booking(
        self,
        service_id: UUID,
        staff_id: UUID,
        slot: TimeSlot,
        customer_name: str,
        customer_phone: str,
        metadata: dict,
    ) -> BookingResult:
        self.create_booking_calls.append(
            {
                "service_id": service_id,
                "staff_id": staff_id,
                "slot": slot,
                "customer_name": customer_name,
                "customer_phone": customer_phone,
                "metadata": metadata,
            }
        )
        if self.fail_create_booking:
            raise CalComError("fallo simulado de create_booking")

        booking_uid = f"fake-booking-{uuid4()}"
        result = BookingResult(
            booking_uid=booking_uid,
            status="confirmed",
            starts_at=slot.starts_at,
            ends_at=slot.ends_at,
            metadata=dict(metadata),
        )
        self.bookings[booking_uid] = result
        # El slot reservado ya no aparece disponible para futuras consultas.
        key = (service_id, staff_id)
        self.slots_by_key[key] = [
            s for s in self.slots_by_key.get(key, []) if s != slot
        ]
        return result

    async def cancel_booking(self, booking_uid: str) -> None:
        self.cancelled_booking_uids.append(booking_uid)
        existing = self.bookings.get(booking_uid)
        if existing is not None:
            self.bookings[booking_uid] = BookingResult(
                booking_uid=existing.booking_uid,
                status="cancelled",
                starts_at=existing.starts_at,
                ends_at=existing.ends_at,
                metadata=existing.metadata,
            )

    async def find_booking_by_metadata(self, metadata_filter: dict) -> BookingResult | None:
        for result in self.bookings.values():
            if all(result.metadata.get(k) == v for k, v in metadata_filter.items()):
                return result
        return None


@dataclass
class FakeMessagingProvider:
    """`MessagingProvider` en memoria: guarda cada envío "simulado" en
    `sent` para que los tests puedan verificar qué se le habría mandado al
    cliente, sin tocar ninguna API real (mismo espíritu que
    `infrastructure/whatsapp/stub_messaging_provider.py`, pero sin
    persistencia en disco — ese detalle es exclusivo del stub real)."""

    sent: list[dict] = field(default_factory=list)

    async def send_buttons(
        self, to: str, body: str, options: list[tuple[str, str]]
    ) -> str:
        message_id = f"fake-msg-{uuid4()}"
        self.sent.append(
            {"kind": "buttons", "to": to, "body": body, "options": options, "id": message_id}
        )
        return message_id

    async def send_text(self, to: str, body: str) -> str:
        message_id = f"fake-msg-{uuid4()}"
        self.sent.append({"kind": "text", "to": to, "body": body, "id": message_id})
        return message_id

    async def send_template(self, to: str, template_name: str, params: dict) -> str:
        message_id = f"fake-msg-{uuid4()}"
        self.sent.append(
            {
                "kind": "template",
                "to": to,
                "template_name": template_name,
                "params": params,
                "id": message_id,
            }
        )
        return message_id
