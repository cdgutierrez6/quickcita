"""RFC-003/RFC-008a: caso de uso de creación de citas. Implementa EXACTO el
flujo ya diseñado y verificado (ver README → "Idempotencia de
booking_create") — el orden de los 4 pasos no se reordena ni se simplifica.

Por qué el PASO 2 (llamar a Cal.com) está FUERA de cualquier transacción de
Postgres: una llamada HTTP puede tardar segundos; mantener una transacción
abierta todo ese tiempo retendría locks (el EXCLUDE constraint sobre
`appointments` ya es un índice GiST, caro de bloquear) y, si Postgres se
cae a mitad de la espera, no hay forma de saber si Cal.com alcanzó a crear
la reserva. El PASO 1 reserva el slot ANTES de llamar al proveedor
precisamente para que un reintento legítimo del mismo cliente (misma
`idempotency_key`) nunca pueda chocar contra el EXCLUDE — el dueño del
claim es el único que llega a insertar.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from application.ports.booking_provider import BookingProvider
from application.reminder_service import create_reminders_for_appointment
from domain.errors import (
    ExternalProviderError,
    IdempotentRequestInFlightError,
    SlotNoLongerAvailableError,
)
from domain.value_objects import TimeSlot
from infrastructure.alerting import send_alert_email
from infrastructure.db.models import Appointment, IdempotencyKey

logger = logging.getLogger("quickcita.booking")

# SQLSTATE real de Postgres para un EXCLUDE constraint chocado
# (`exclusion_violation`) — ver domain/errors.py::SlotNoLongerAvailableError
# y tests/integration/test_db_invariants.py::TestAppointmentsExcludeConstraint.
_EXCLUSION_VIOLATION_SQLSTATE = "23P01"


@dataclass(frozen=True, slots=True)
class BookingOutcome:
    """Lo que `create_appointment` devuelve en el camino feliz (incluye el
    caso "ya la había creado antes, aquí está la respuesta cacheada" —
    `was_cached` distingue ambos para quien quiera loguear distinto)."""

    appointment_id: UUID
    booking_uid: str
    status: str
    starts_at: datetime
    ends_at: datetime
    was_cached: bool = False


def serialize_booking_outcome(outcome: BookingOutcome) -> dict[str, Any]:
    """Representación JSON-serializable cacheada en `idempotency_keys.response`
    — es lo que se devuelve tal cual en un reintento posterior (PASO 0)."""
    return {
        "appointment_id": str(outcome.appointment_id),
        "booking_uid": outcome.booking_uid,
        "status": outcome.status,
        "starts_at": outcome.starts_at.isoformat(),
        "ends_at": outcome.ends_at.isoformat(),
    }


def deserialize_booking_outcome(cached: dict[str, Any]) -> BookingOutcome:
    return BookingOutcome(
        appointment_id=UUID(cached["appointment_id"]),
        booking_uid=cached["booking_uid"],
        status=cached["status"],
        starts_at=datetime.fromisoformat(cached["starts_at"]),
        ends_at=datetime.fromisoformat(cached["ends_at"]),
        was_cached=True,
    )


class BookingUseCase:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        booking_provider: BookingProvider,
    ) -> None:
        self._session_factory = session_factory
        self._booking_provider = booking_provider

    async def create_appointment(
        self,
        *,
        idempotency_key: str,
        business_id: UUID,
        staff_id: UUID,
        customer_id: UUID,
        service_id: UUID,
        customer_name: str,
        customer_phone: str,
        slot: TimeSlot,
    ) -> BookingOutcome:
        """Crea una cita siguiendo EXACTO el flujo de 4 pasos. Lanza
        `IdempotentRequestInFlightError` (-> HTTP 409 "processing") o
        `SlotNoLongerAvailableError` (-> HTTP 409 "slot_taken") cuando
        corresponde — ver domain/errors.py. Si Cal.com falla (PASO 2), la
        excepción original (`ExternalProviderError`/subclase) se relanza
        después de marcar la cita `failed` y disparar la alerta RFC-011."""

        cached = await self._claim_idempotency_key(idempotency_key)
        if cached is not None:
            return deserialize_booking_outcome(cached)

        appointment_id = await self._reserve_slot(
            idempotency_key=idempotency_key,
            business_id=business_id,
            staff_id=staff_id,
            customer_id=customer_id,
            service_id=service_id,
            slot=slot,
        )

        metadata = {
            "business_id": str(business_id),
            "staff_id": str(staff_id),
            "customer_id": str(customer_id),
            "service_id": str(service_id),
            "starts_at": slot.starts_at.isoformat(),
            "idempotency_key": idempotency_key,
        }

        try:
            provider_result = await self._booking_provider.create_booking(
                service_id,
                staff_id,
                slot,
                customer_name,
                customer_phone,
                metadata,
            )
        except ExternalProviderError as exc:
            await self._close_as_failed(appointment_id, idempotency_key)
            # `send_alert_email` es síncrona (smtplib, hasta 10s de timeout) —
            # correrla directo bloquearía el event loop completo (API+cron+
            # worker comparten proceso). `asyncio.to_thread` la saca del loop.
            await asyncio.to_thread(
                send_alert_email,
                subject="Falló la creación de una cita en Cal.com",
                body=(
                    f"appointment_id={appointment_id} business_id={business_id} "
                    f"staff_id={staff_id} error={exc}"
                ),
            )
            raise

        outcome = BookingOutcome(
            appointment_id=appointment_id,
            booking_uid=provider_result.booking_uid,
            status="confirmed",
            starts_at=provider_result.starts_at,
            ends_at=provider_result.ends_at,
        )
        await self._close_as_confirmed(appointment_id, idempotency_key, outcome)
        return outcome

    # ------------------------------------------------------------------ #
    # PASO 0
    # ------------------------------------------------------------------ #
    async def _claim_idempotency_key(self, key: str) -> dict[str, Any] | None:
        """Devuelve la respuesta cacheada si YA existía (y ya se cerró),
        o `None` si este caller acaba de ganar el claim (debe seguir con
        el PASO 1). Lanza `IdempotentRequestInFlightError` si la key ya
        existe pero todavía no tiene `response` (otro intento en vuelo)."""
        async with self._session_factory() as session:
            stmt = (
                pg_insert(IdempotencyKey)
                .values(key=key, scope="booking_create")
                .on_conflict_do_nothing(index_elements=["key"])
                .returning(IdempotencyKey.key)
            )
            result = await session.execute(stmt)
            await session.commit()
            if result.first() is not None:
                return None  # Ganamos el claim — seguir con PASO 1.

            existing = await session.execute(
                select(IdempotencyKey.response).where(IdempotencyKey.key == key)
            )
            response = existing.scalar_one_or_none()
            if response is not None:
                return response
            raise IdempotentRequestInFlightError(
                f"idempotency_key={key} ya tiene un claim abierto sin respuesta."
            )

    # ------------------------------------------------------------------ #
    # PASO 1
    # ------------------------------------------------------------------ #
    async def _reserve_slot(
        self,
        *,
        idempotency_key: str,
        business_id: UUID,
        staff_id: UUID,
        customer_id: UUID,
        service_id: UUID,
        slot: TimeSlot,
    ) -> UUID:
        async with self._session_factory() as session:
            appointment = Appointment(
                business_id=business_id,
                staff_id=staff_id,
                customer_id=customer_id,
                service_id=service_id,
                starts_at=slot.starts_at,
                ends_at=slot.ends_at,
                idempotency_key=idempotency_key,
            )
            session.add(appointment)
            try:
                await session.flush()
                appointment_id = appointment.id
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                sqlstate = getattr(exc.orig, "sqlstate", None)
                if sqlstate != _EXCLUSION_VIOLATION_SQLSTATE:
                    raise
                await self._delete_orphaned_claim(idempotency_key)
                raise SlotNoLongerAvailableError(
                    f"staff_id={staff_id} ya no tiene libre "
                    f"{slot.starts_at.isoformat()}–{slot.ends_at.isoformat()}."
                ) from exc
            return appointment_id

    async def _delete_orphaned_claim(self, idempotency_key: str) -> None:
        """Borra el claim de PASO 0 cuando PASO 1 chocó con el EXCLUDE —
        nunca insertamos antes con esta key, así que no hay nada que
        cachear ni ningún appointment que limpiar, solo el claim huérfano."""
        async with self._session_factory() as session:
            await session.execute(
                IdempotencyKey.__table__.delete().where(
                    IdempotencyKey.key == idempotency_key
                )
            )
            await session.commit()

    # ------------------------------------------------------------------ #
    # PASO 3
    # ------------------------------------------------------------------ #
    async def _close_as_confirmed(
        self, appointment_id: UUID, idempotency_key: str, outcome: BookingOutcome
    ) -> None:
        async with self._session_factory() as session:
            await session.execute(
                Appointment.__table__.update()
                .where(Appointment.id == appointment_id)
                .values(
                    status="confirmed",
                    cal_com_booking_uid=outcome.booking_uid,
                    updated_at=datetime.now(timezone.utc),
                )
            )
            await session.execute(
                IdempotencyKey.__table__.update()
                .where(IdempotencyKey.key == idempotency_key)
                .values(response=serialize_booking_outcome(outcome))
            )
            await session.commit()

        async with self._session_factory() as reminder_session:
            appt = await reminder_session.get(Appointment, appointment_id)
            if appt is None:
                return
            try:
                await create_reminders_for_appointment(
                    reminder_session,
                    appointment_id=appointment_id,
                    business_id=appt.business_id,
                    starts_at=appt.starts_at,
                )
            except Exception as exc:  # noqa: BLE001 — ver comentario abajo.
                # El booking YA es un hecho consumado en este punto (PASO 3 de
                # arriba cerró y comiteó su propia transacción): un fallo al
                # crear los recordatorios es una conveniencia operativa rota,
                # NUNCA debe propagarse como si el booking hubiera fallado.
                # Se loguea + alerta (RFC-011) y se sigue de largo, sin relanzar.
                logger.error(
                    "create_reminders_failed_after_confirmed",
                    extra={"appointment_id": str(appointment_id), "error": str(exc)},
                )
                await asyncio.to_thread(
                    send_alert_email,
                    subject="Falló la creación de recordatorios tras confirmar una cita",
                    body=(
                        f"appointment_id={appointment_id} business_id={appt.business_id} "
                        f"error={exc}"
                    ),
                )

    async def _close_as_failed(self, appointment_id: UUID, idempotency_key: str) -> None:
        """Nunca se cachea un "failed" como si fuera una respuesta exitosa
        (README: "si Cal.com falló: se borra el claim") — así un reintento
        legítimo del mismo cliente puede volver a intentarlo desde cero en
        vez de quedar atascado con un claim que apunta a una cita muerta."""
        async with self._session_factory() as session:
            await session.execute(
                Appointment.__table__.update()
                .where(Appointment.id == appointment_id)
                .values(status="failed", updated_at=datetime.now(timezone.utc))
            )
            await session.execute(
                IdempotencyKey.__table__.delete().where(
                    IdempotencyKey.key == idempotency_key
                )
            )
            await session.commit()
