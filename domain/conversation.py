"""Máquina de estados de la conversación de WhatsApp (RFC-004) — lógica PURA,
sin IO. `transition()` es una función pura: `(estado_actual, evento, context,
guards) -> (estado_nuevo, context_nuevo, lista_de_efectos)`.

Los `Effect` son descripciones (dataclasses) de "qué habría que hacer", NUNCA
llamadas directas a `BookingProvider`/`MessagingProvider` — eso lo interpreta
la capa `application/` (RFC-007, pendiente: el dispatcher que recibe el
webhook de WhatsApp y llama a `transition()` + ejecuta los efectos, bloqueado
junto con el envío real RFC-006). Por eso este módulo no importa `httpx`,
`asyncpg` ni ningún puerto: no tiene nada que resolver por su cuenta, todo lo
que necesita para decidir (los `guards`) se lo pasa el caller, ya resuelto
contra la base de datos / `BookingProvider` ANTES de llamar a `transition()`.

Dos resoluciones de diseño necesarias para implementar la tabla tal cual fue
dada (no cambian el comportamiento descrito, solo lo hacen ejecutable):

1. **`flow_intent` en el contexto.** La tabla reusa el mismo estado
   `eligiendo_cita_a_cancelar` tanto para "cancelar" como para "reprogramar"
   (texto literal: "idle + QUIERO_REPROGRAMAR ... -> eligiendo_cita_a_cancelar
   (reusa seleccion, luego pasa a reprogramando tras CITA_SELECCIONADA)"). Sin
   guardar en algún lado CUÁL de los dos intents originó la selección, el
   evento `CITA_SELECCIONADA` no podría saber si debe ir a `cancelando_cita` o
   a `reprogramando` — son el mismo (estado, evento), dos destinos distintos
   según el intent. `context.flow_intent` es ese dato explícito.
2. **Combinaciones (estado, evento) no listadas en la tabla.** Para no tronar
   la conversación de un cliente real ante un evento inesperado en un estado
   donde no está definido, se tratan igual que `MENSAJE_NO_RECONOCIDO`: sin
   cambio de estado/contexto, reenviar el menú del estado actual. Es una
   decisión de robustez de esta implementación, no parte de la tabla
   original — está probada explícitamente como su propio caso en
   `tests/test_conversation.py`, distinguible de los 19 casos de la tabla.

Default J (profesional sin preferencia): si `PROFESIONAL_SELECCIONADO` llega
con `payload["staff_id"] is None`, se resuelve con `guards.nearest_staff_id`
(el profesional del slot más próximo entre los staff elegibles) en vez de
exigir que el cliente elija explícitamente.
Default K (reprogramar): mantener el mismo `staff_id` de la cita original —
`guards.original_staff_id` se copia a `context.staff_id` al entrar a
`reprogramando`, salvo que el cliente pida cambiarlo explícitamente (fuera de
alcance de esta tabla: no hay evento para "cambiar de staff durante
reprogramación" todavía).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from domain.value_objects import TimeSlot


class DialogState(StrEnum):
    IDLE = "idle"
    ELIGIENDO_SERVICIO = "eligiendo_servicio"
    ELIGIENDO_PROFESIONAL = "eligiendo_profesional"
    ELIGIENDO_HORARIO = "eligiendo_horario"
    CONFIRMANDO_CITA = "confirmando_cita"
    ELIGIENDO_CITA_A_CANCELAR = "eligiendo_cita_a_cancelar"
    CANCELANDO_CITA = "cancelando_cita"
    REPROGRAMANDO = "reprogramando"


class DialogEvent(StrEnum):
    QUIERO_AGENDAR = "QUIERO_AGENDAR"
    SERVICIO_SELECCIONADO = "SERVICIO_SELECCIONADO"
    PROFESIONAL_SELECCIONADO = "PROFESIONAL_SELECCIONADO"
    HORARIO_SELECCIONADO = "HORARIO_SELECCIONADO"
    CONFIRMA_SI = "CONFIRMA_SI"
    CONFIRMA_NO = "CONFIRMA_NO"
    QUIERO_CANCELAR = "QUIERO_CANCELAR"
    CITA_SELECCIONADA = "CITA_SELECCIONADA"
    CANCELACION_CONFIRMADA = "CANCELACION_CONFIRMADA"
    QUIERO_REPROGRAMAR = "QUIERO_REPROGRAMAR"
    TIMEOUT_EXPIRADO = "TIMEOUT_EXPIRADO"
    MENSAJE_NO_RECONOCIDO = "MENSAJE_NO_RECONOCIDO"


FlowIntent = Literal["cancelar", "reprogramar"]


@dataclass(frozen=True, slots=True)
class ConversationEvent:
    """Evento entrante + el payload mínimo que trae (ids seleccionados por
    el cliente). `payload` es un dict genérico (no una subclase por evento)
    a propósito: mantiene `transition()` con una sola firma y evita 12
    dataclasses de evento para un payload de 0-1 campos cada uno."""

    kind: DialogEvent
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ConversationContext:
    """Estado de negocio acumulado durante el flujo. Inmutable: cada
    transición construye un `ConversationContext` nuevo vía `replace()`,
    nunca muta el que recibió."""

    service_id: UUID | None = None
    staff_id: UUID | None = None
    candidate_staff_ids: tuple[UUID, ...] = ()
    slot: TimeSlot | None = None
    appointment_to_cancel_id: UUID | None = None
    draft_appointment_id: UUID | None = None
    flow_intent: FlowIntent | None = None

    @staticmethod
    def empty() -> "ConversationContext":
        return ConversationContext()


@dataclass(frozen=True, slots=True)
class GuardsData:
    """Todo lo que `transition()` necesita para decidir, YA resuelto por el
    caller contra Postgres y/o `BookingProvider` antes de invocar la función
    pura. Todos los campos son opcionales con default seguro: cada rama de
    `transition()` solo lee los que le corresponden a su (estado, evento)."""

    has_active_services: bool = False
    eligible_staff_ids_for_service: tuple[UUID, ...] = ()
    nearest_staff_id: UUID | None = None
    slot_still_available: bool = False
    has_future_confirmed_appointments: bool = False
    selected_appointment_belongs_to_customer: bool = False
    original_staff_id: UUID | None = None


class Effect:
    """Marcador base — nunca se instancia directamente. Una lista de
    `Effect` es lo único que `transition()` devuelve como "efecto secundario
    pedido"; interpretarlos (listar de verdad, llamar a un puerto, mandar un
    mensaje) es trabajo de `application/`, nunca de este módulo."""


@dataclass(frozen=True, slots=True)
class ListServicesEffect(Effect):
    pass


@dataclass(frozen=True, slots=True)
class NoServicesAvailableEffect(Effect):
    pass


@dataclass(frozen=True, slots=True)
class StaffingErrorEffect(Effect):
    """`count_active_staff_for(service) == 0`: un servicio activo sin ningún
    staff elegible es un error de configuración del negocio, no del
    cliente — se loguea (de ahí el nombre) además de mostrar un mensaje
    genérico."""

    service_id: UUID


@dataclass(frozen=True, slots=True)
class ListProfessionalsEffect(Effect):
    service_id: UUID
    candidate_staff_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class RefreshProfessionalsEffect(Effect):
    service_id: UUID
    candidate_staff_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class ListSlotsEffect(Effect):
    service_id: UUID
    staff_id: UUID


@dataclass(frozen=True, slots=True)
class RefreshSlotsEffect(Effect):
    service_id: UUID
    staff_id: UUID


@dataclass(frozen=True, slots=True)
class ShowBookingSummaryEffect(Effect):
    context: ConversationContext


@dataclass(frozen=True, slots=True)
class ExecuteBookingEffect(Effect):
    """`context.draft_appointment_id is not None` distingue "crear cita
    nueva" de "confirmar una reprogramación" — ambos casos llegan al mismo
    (estado, evento) `confirmando_cita + CONFIRMA_SI`, así que es
    `application/booking_use_case.py` (no esta capa) quien lee ese campo
    para decidir qué camino ejecutar."""

    context: ConversationContext


@dataclass(frozen=True, slots=True)
class DiscardSlotEffect(Effect):
    pass


@dataclass(frozen=True, slots=True)
class ListCancellableAppointmentsEffect(Effect):
    pass


@dataclass(frozen=True, slots=True)
class NoAppointmentsToCancelEffect(Effect):
    pass


@dataclass(frozen=True, slots=True)
class ExecuteCancellationEffect(Effect):
    appointment_id: UUID


@dataclass(frozen=True, slots=True)
class ResendCurrentMenuEffect(Effect):
    state: DialogState


TransitionResult = tuple[DialogState, ConversationContext, list[Effect]]


def _resolve_selected_staff(
    event: ConversationEvent, guards: GuardsData
) -> UUID:
    """`SERVICIO_SELECCIONADO`/`PROFESIONAL_SELECCIONADO` con
    `staff_id=None` en el payload significa "sin preferencia" (Default J):
    se resuelve con `guards.nearest_staff_id`."""
    staff_id = event.payload.get("staff_id")
    if staff_id is None:
        if guards.nearest_staff_id is None:
            raise ValueError(
                "PROFESIONAL_SELECCIONADO sin preferencia pero "
                "guards.nearest_staff_id no fue resuelto por el caller."
            )
        return guards.nearest_staff_id
    return staff_id


def transition(
    state: DialogState,
    event: ConversationEvent,
    context: ConversationContext,
    guards: GuardsData,
) -> TransitionResult:
    # --- Catch-alls válidos en CUALQUIER estado (se evalúan primero) -----
    if event.kind is DialogEvent.MENSAJE_NO_RECONOCIDO:
        return state, context, [ResendCurrentMenuEffect(state=state)]

    if event.kind is DialogEvent.TIMEOUT_EXPIRADO:
        if state is DialogState.IDLE:
            # No especificado en la tabla ("cualquiera NO idle"): en idle no
            # hay nada que limpiar, no-op explícito.
            return state, context, []
        return DialogState.IDLE, ConversationContext.empty(), []

    # --- idle --------------------------------------------------------
    if state is DialogState.IDLE and event.kind is DialogEvent.QUIERO_AGENDAR:
        if guards.has_active_services:
            return DialogState.ELIGIENDO_SERVICIO, context, [ListServicesEffect()]
        return DialogState.IDLE, context, [NoServicesAvailableEffect()]

    if state is DialogState.IDLE and event.kind is DialogEvent.QUIERO_CANCELAR:
        if guards.has_future_confirmed_appointments:
            new_context = replace(context, flow_intent="cancelar")
            return (
                DialogState.ELIGIENDO_CITA_A_CANCELAR,
                new_context,
                [ListCancellableAppointmentsEffect()],
            )
        return DialogState.IDLE, context, [NoAppointmentsToCancelEffect()]

    if state is DialogState.IDLE and event.kind is DialogEvent.QUIERO_REPROGRAMAR:
        if guards.has_future_confirmed_appointments:
            new_context = replace(context, flow_intent="reprogramar")
            return (
                DialogState.ELIGIENDO_CITA_A_CANCELAR,
                new_context,
                [ListCancellableAppointmentsEffect()],
            )
        return DialogState.IDLE, context, [NoAppointmentsToCancelEffect()]

    # --- eligiendo_servicio -------------------------------------------
    if (
        state is DialogState.ELIGIENDO_SERVICIO
        and event.kind is DialogEvent.SERVICIO_SELECCIONADO
    ):
        service_id: UUID = event.payload["service_id"]
        eligible = guards.eligible_staff_ids_for_service
        new_context = replace(context, service_id=service_id)

        if len(eligible) == 0:
            return (
                DialogState.ELIGIENDO_SERVICIO,
                context,
                [StaffingErrorEffect(service_id=service_id)],
            )
        if len(eligible) == 1:
            new_context = replace(new_context, staff_id=eligible[0])
            return (
                DialogState.ELIGIENDO_HORARIO,
                new_context,
                [ListSlotsEffect(service_id=service_id, staff_id=eligible[0])],
            )
        new_context = replace(new_context, candidate_staff_ids=eligible)
        return (
            DialogState.ELIGIENDO_PROFESIONAL,
            new_context,
            [ListProfessionalsEffect(service_id=service_id, candidate_staff_ids=eligible)],
        )

    # --- eligiendo_profesional -----------------------------------------
    if (
        state is DialogState.ELIGIENDO_PROFESIONAL
        and event.kind is DialogEvent.PROFESIONAL_SELECCIONADO
    ):
        staff_id = _resolve_selected_staff(event, guards)
        service_id = context.service_id
        assert service_id is not None  # invariante: se llegó aquí vía SERVICIO_SELECCIONADO

        if staff_id in context.candidate_staff_ids:
            new_context = replace(context, staff_id=staff_id)
            return (
                DialogState.ELIGIENDO_HORARIO,
                new_context,
                [ListSlotsEffect(service_id=service_id, staff_id=staff_id)],
            )
        return (
            DialogState.ELIGIENDO_PROFESIONAL,
            context,
            [
                RefreshProfessionalsEffect(
                    service_id=service_id, candidate_staff_ids=context.candidate_staff_ids
                )
            ],
        )

    # --- eligiendo_horario -----------------------------------------------
    if (
        state is DialogState.ELIGIENDO_HORARIO
        and event.kind is DialogEvent.HORARIO_SELECCIONADO
    ):
        slot: TimeSlot = event.payload["slot"]
        service_id = context.service_id
        staff_id = context.staff_id
        assert service_id is not None and staff_id is not None

        if guards.slot_still_available:
            new_context = replace(context, slot=slot)
            return (
                DialogState.CONFIRMANDO_CITA,
                new_context,
                [ShowBookingSummaryEffect(context=new_context)],
            )
        return (
            DialogState.ELIGIENDO_HORARIO,
            context,
            [RefreshSlotsEffect(service_id=service_id, staff_id=staff_id)],
        )

    # --- confirmando_cita --------------------------------------------
    if state is DialogState.CONFIRMANDO_CITA and event.kind is DialogEvent.CONFIRMA_SI:
        # El contexto persistido vuelve a quedar limpio (mismo criterio que
        # CANCELACION_CONFIRMADA/TIMEOUT_EXPIRADO: "volver a idle" siempre
        # resetea — ver docstring del módulo). El efecto recibe el snapshot
        # de ANTES de limpiar, así que no pierde los datos que necesita para
        # ejecutar el booking real.
        return DialogState.IDLE, ConversationContext.empty(), [ExecuteBookingEffect(context=context)]

    if state is DialogState.CONFIRMANDO_CITA and event.kind is DialogEvent.CONFIRMA_NO:
        new_context = replace(context, slot=None)
        return DialogState.ELIGIENDO_HORARIO, new_context, [DiscardSlotEffect()]

    # --- eligiendo_cita_a_cancelar ---------------------------------------
    if (
        state is DialogState.ELIGIENDO_CITA_A_CANCELAR
        and event.kind is DialogEvent.CITA_SELECCIONADA
    ):
        appointment_id: UUID = event.payload["appointment_id"]
        if not guards.selected_appointment_belongs_to_customer:
            # No definido explícito en la tabla para "no pertenece" — se
            # trata como el catch-all de robustez (ver docstring del
            # módulo): no cambia de estado, reenvía el menú actual.
            return (
                DialogState.ELIGIENDO_CITA_A_CANCELAR,
                context,
                [ResendCurrentMenuEffect(state=state)],
            )

        if context.flow_intent == "reprogramar":
            new_context = replace(
                context,
                appointment_to_cancel_id=appointment_id,
                draft_appointment_id=appointment_id,
                staff_id=guards.original_staff_id,
            )
            return (
                DialogState.REPROGRAMANDO,
                new_context,
                [ListSlotsEffect(service_id=context.service_id, staff_id=guards.original_staff_id)]
                if context.service_id and guards.original_staff_id
                else [],
            )

        new_context = replace(context, appointment_to_cancel_id=appointment_id)
        return DialogState.CANCELANDO_CITA, new_context, []

    # --- cancelando_cita -----------------------------------------------
    if (
        state is DialogState.CANCELANDO_CITA
        and event.kind is DialogEvent.CANCELACION_CONFIRMADA
    ):
        appointment_id = context.appointment_to_cancel_id
        assert appointment_id is not None
        return (
            DialogState.IDLE,
            ConversationContext.empty(),
            [ExecuteCancellationEffect(appointment_id=appointment_id)],
        )

    # --- reprogramando ---------------------------------------------------
    if state is DialogState.REPROGRAMANDO and event.kind is DialogEvent.HORARIO_SELECCIONADO:
        slot = event.payload["slot"]
        new_context = replace(context, slot=slot)
        return (
            DialogState.CONFIRMANDO_CITA,
            new_context,
            [ShowBookingSummaryEffect(context=new_context)],
        )

    # --- combinación (estado, evento) no definida en la tabla ------------
    return state, context, [ResendCurrentMenuEffect(state=state)]
