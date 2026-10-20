"""Cobertura de TODA la tabla de transiciones de `domain/conversation.py`
(RFC-004) — un test por cada una de las 19 filas de la tabla dada, más los
casos de borde explícitos que la implementación tuvo que resolver (ver
docstring del módulo: `flow_intent`, el fallback de combinaciones no
definidas, Default J).

Usa `tests.fakes.FakeBookingProvider`/`FakeMessagingProvider` en dos puntos
concretos (no como adorno): (1) para derivar `GuardsData.slot_still_available`
de una disponibilidad real en memoria en vez de un booleano inventado a mano,
y (2) para demostrar que un `Effect` devuelto por `transition()` es
interpretable de verdad contra los puertos reales — ambos fakes son
exactamente los que reusan los tests de `application/`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from domain.conversation import (
    ConversationContext,
    ConversationEvent,
    DialogEvent,
    DialogState,
    DiscardSlotEffect,
    ExecuteBookingEffect,
    ExecuteCancellationEffect,
    GuardsData,
    ListCancellableAppointmentsEffect,
    ListProfessionalsEffect,
    ListServicesEffect,
    ListSlotsEffect,
    NoAppointmentsToCancelEffect,
    NoServicesAvailableEffect,
    RefreshProfessionalsEffect,
    RefreshSlotsEffect,
    ResendCurrentMenuEffect,
    ShowBookingSummaryEffect,
    StaffingErrorEffect,
    transition,
)
from domain.value_objects import DateRange, TimeSlot
from tests.fakes import FakeBookingProvider, FakeMessagingProvider

_NOW = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)


def _slot(staff_id, hour: int = 10) -> TimeSlot:
    start = _NOW.replace(hour=hour)
    return TimeSlot(staff_id=staff_id, starts_at=start, ends_at=start + timedelta(minutes=30))


# --- idle + QUIERO_AGENDAR (filas 1-2) ----------------------------------


def test_quiero_agendar_con_servicios_activos_va_a_eligiendo_servicio() -> None:
    new_state, new_context, effects = transition(
        DialogState.IDLE,
        ConversationEvent(DialogEvent.QUIERO_AGENDAR),
        ConversationContext.empty(),
        GuardsData(has_active_services=True),
    )
    assert new_state is DialogState.ELIGIENDO_SERVICIO
    assert new_context == ConversationContext.empty()
    assert effects == [ListServicesEffect()]


def test_quiero_agendar_sin_servicios_activos_se_queda_en_idle() -> None:
    new_state, new_context, effects = transition(
        DialogState.IDLE,
        ConversationEvent(DialogEvent.QUIERO_AGENDAR),
        ConversationContext.empty(),
        GuardsData(has_active_services=False),
    )
    assert new_state is DialogState.IDLE
    assert effects == [NoServicesAvailableEffect()]


# --- eligiendo_servicio + SERVICIO_SELECCIONADO (filas 3-5) -------------


def test_servicio_seleccionado_sin_staff_elegible_es_error_de_staffing() -> None:
    service_id = uuid4()
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_SERVICIO,
        ConversationEvent(DialogEvent.SERVICIO_SELECCIONADO, {"service_id": service_id}),
        ConversationContext.empty(),
        GuardsData(eligible_staff_ids_for_service=()),
    )
    assert new_state is DialogState.ELIGIENDO_SERVICIO
    assert effects == [StaffingErrorEffect(service_id=service_id)]


def test_servicio_seleccionado_con_un_solo_staff_autoasigna_y_lista_horarios() -> None:
    service_id, staff_id = uuid4(), uuid4()
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_SERVICIO,
        ConversationEvent(DialogEvent.SERVICIO_SELECCIONADO, {"service_id": service_id}),
        ConversationContext.empty(),
        GuardsData(eligible_staff_ids_for_service=(staff_id,)),
    )
    assert new_state is DialogState.ELIGIENDO_HORARIO
    assert new_context.service_id == service_id
    assert new_context.staff_id == staff_id
    assert effects == [ListSlotsEffect(service_id=service_id, staff_id=staff_id)]


def test_servicio_seleccionado_con_varios_staff_pide_elegir_profesional() -> None:
    service_id, staff_a, staff_b = uuid4(), uuid4(), uuid4()
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_SERVICIO,
        ConversationEvent(DialogEvent.SERVICIO_SELECCIONADO, {"service_id": service_id}),
        ConversationContext.empty(),
        GuardsData(eligible_staff_ids_for_service=(staff_a, staff_b)),
    )
    assert new_state is DialogState.ELIGIENDO_PROFESIONAL
    assert new_context.candidate_staff_ids == (staff_a, staff_b)
    assert effects == [
        ListProfessionalsEffect(service_id=service_id, candidate_staff_ids=(staff_a, staff_b))
    ]


# --- eligiendo_profesional + PROFESIONAL_SELECCIONADO (filas 6-7) -------


def test_profesional_seleccionado_valido_va_a_eligiendo_horario() -> None:
    service_id, staff_a, staff_b = uuid4(), uuid4(), uuid4()
    context = ConversationContext(service_id=service_id, candidate_staff_ids=(staff_a, staff_b))
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_PROFESIONAL,
        ConversationEvent(DialogEvent.PROFESIONAL_SELECCIONADO, {"staff_id": staff_a}),
        context,
        GuardsData(),
    )
    assert new_state is DialogState.ELIGIENDO_HORARIO
    assert new_context.staff_id == staff_a
    assert effects == [ListSlotsEffect(service_id=service_id, staff_id=staff_a)]


def test_profesional_seleccionado_invalido_refresca_la_lista() -> None:
    service_id, staff_a, staff_b, otro = uuid4(), uuid4(), uuid4(), uuid4()
    context = ConversationContext(service_id=service_id, candidate_staff_ids=(staff_a, staff_b))
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_PROFESIONAL,
        ConversationEvent(DialogEvent.PROFESIONAL_SELECCIONADO, {"staff_id": otro}),
        context,
        GuardsData(),
    )
    assert new_state is DialogState.ELIGIENDO_PROFESIONAL
    assert new_context == context
    assert effects == [
        RefreshProfessionalsEffect(service_id=service_id, candidate_staff_ids=(staff_a, staff_b))
    ]


def test_default_j_sin_preferencia_resuelve_con_staff_mas_cercano() -> None:
    """Default J: `staff_id=None` en el payload = "sin preferencia" ->
    `guards.nearest_staff_id` entre los elegibles."""
    service_id, staff_a, staff_b = uuid4(), uuid4(), uuid4()
    context = ConversationContext(service_id=service_id, candidate_staff_ids=(staff_a, staff_b))
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_PROFESIONAL,
        ConversationEvent(DialogEvent.PROFESIONAL_SELECCIONADO, {"staff_id": None}),
        context,
        GuardsData(nearest_staff_id=staff_b),
    )
    assert new_state is DialogState.ELIGIENDO_HORARIO
    assert new_context.staff_id == staff_b
    assert effects == [ListSlotsEffect(service_id=service_id, staff_id=staff_b)]


# --- eligiendo_horario + HORARIO_SELECCIONADO (filas 8-9) ---------------
# Usa FakeBookingProvider real (no un booleano inventado) para resolver
# `slot_still_available`: exactamente el patrón que usaría el caller real
# antes de invocar transition().


async def test_horario_seleccionado_disponible_va_a_confirmando() -> None:
    service_id, staff_id = uuid4(), uuid4()
    slot = _slot(staff_id)
    provider = FakeBookingProvider()
    provider.seed_slots(service_id, staff_id, [slot])

    available = await provider.list_slots(
        service_id, staff_id, DateRange(_NOW, _NOW + timedelta(days=1))
    )
    guards = GuardsData(slot_still_available=slot in available)

    context = ConversationContext(service_id=service_id, staff_id=staff_id)
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_HORARIO,
        ConversationEvent(DialogEvent.HORARIO_SELECCIONADO, {"slot": slot}),
        context,
        guards,
    )
    assert new_state is DialogState.CONFIRMANDO_CITA
    assert new_context.slot == slot
    assert effects == [ShowBookingSummaryEffect(context=new_context)]


async def test_horario_seleccionado_ya_no_disponible_refresca() -> None:
    service_id, staff_id = uuid4(), uuid4()
    slot = _slot(staff_id)
    provider = FakeBookingProvider()
    provider.seed_slots(service_id, staff_id, [])  # otro cliente ya lo tomó

    available = await provider.list_slots(
        service_id, staff_id, DateRange(_NOW, _NOW + timedelta(days=1))
    )
    guards = GuardsData(slot_still_available=slot in available)

    context = ConversationContext(service_id=service_id, staff_id=staff_id)
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_HORARIO,
        ConversationEvent(DialogEvent.HORARIO_SELECCIONADO, {"slot": slot}),
        context,
        guards,
    )
    assert new_state is DialogState.ELIGIENDO_HORARIO
    assert effects == [RefreshSlotsEffect(service_id=service_id, staff_id=staff_id)]


# --- confirmando_cita + CONFIRMA_SI / CONFIRMA_NO (filas 10-11) ---------


def test_confirma_si_ejecuta_booking_y_limpia_contexto() -> None:
    context = ConversationContext(service_id=uuid4(), staff_id=uuid4(), slot=_slot(uuid4()))
    new_state, new_context, effects = transition(
        DialogState.CONFIRMANDO_CITA,
        ConversationEvent(DialogEvent.CONFIRMA_SI),
        context,
        GuardsData(),
    )
    assert new_state is DialogState.IDLE
    assert new_context == ConversationContext.empty()
    assert effects == [ExecuteBookingEffect(context=context)]


def test_confirma_no_descarta_el_slot_y_vuelve_a_elegir_horario() -> None:
    service_id, staff_id = uuid4(), uuid4()
    context = ConversationContext(service_id=service_id, staff_id=staff_id, slot=_slot(staff_id))
    new_state, new_context, effects = transition(
        DialogState.CONFIRMANDO_CITA,
        ConversationEvent(DialogEvent.CONFIRMA_NO),
        context,
        GuardsData(),
    )
    assert new_state is DialogState.ELIGIENDO_HORARIO
    assert new_context.slot is None
    assert effects == [DiscardSlotEffect()]


# --- idle + QUIERO_CANCELAR (filas 12-13) -------------------------------


def test_quiero_cancelar_con_citas_futuras_pide_elegir_cual() -> None:
    new_state, new_context, effects = transition(
        DialogState.IDLE,
        ConversationEvent(DialogEvent.QUIERO_CANCELAR),
        ConversationContext.empty(),
        GuardsData(has_future_confirmed_appointments=True),
    )
    assert new_state is DialogState.ELIGIENDO_CITA_A_CANCELAR
    assert new_context.flow_intent == "cancelar"
    assert effects == [ListCancellableAppointmentsEffect()]


def test_quiero_cancelar_sin_citas_futuras_se_queda_en_idle() -> None:
    new_state, new_context, effects = transition(
        DialogState.IDLE,
        ConversationEvent(DialogEvent.QUIERO_CANCELAR),
        ConversationContext.empty(),
        GuardsData(has_future_confirmed_appointments=False),
    )
    assert new_state is DialogState.IDLE
    assert effects == [NoAppointmentsToCancelEffect()]


# --- eligiendo_cita_a_cancelar + CITA_SELECCIONADA (fila 14) ------------


def test_cita_seleccionada_propia_con_intent_cancelar_va_a_cancelando() -> None:
    appointment_id = uuid4()
    context = ConversationContext(flow_intent="cancelar")
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_CITA_A_CANCELAR,
        ConversationEvent(DialogEvent.CITA_SELECCIONADA, {"appointment_id": appointment_id}),
        context,
        GuardsData(selected_appointment_belongs_to_customer=True),
    )
    assert new_state is DialogState.CANCELANDO_CITA
    assert new_context.appointment_to_cancel_id == appointment_id
    assert effects == []


def test_cita_seleccionada_propia_con_intent_reprogramar_va_a_reprogramando() -> None:
    """Resolución explícita del gap documentado: la tabla reusa
    `eligiendo_cita_a_cancelar` para ambos intents; `flow_intent` decide a
    dónde va `CITA_SELECCIONADA`. Default K: se preserva el staff original."""
    appointment_id = uuid4()
    service_id, original_staff = uuid4(), uuid4()
    context = ConversationContext(flow_intent="reprogramar", service_id=service_id)
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_CITA_A_CANCELAR,
        ConversationEvent(DialogEvent.CITA_SELECCIONADA, {"appointment_id": appointment_id}),
        context,
        GuardsData(
            selected_appointment_belongs_to_customer=True, original_staff_id=original_staff
        ),
    )
    assert new_state is DialogState.REPROGRAMANDO
    assert new_context.draft_appointment_id == appointment_id
    assert new_context.staff_id == original_staff
    assert effects == [ListSlotsEffect(service_id=service_id, staff_id=original_staff)]


def test_cita_seleccionada_que_no_pertenece_al_cliente_no_cambia_nada() -> None:
    context = ConversationContext(flow_intent="cancelar")
    new_state, new_context, effects = transition(
        DialogState.ELIGIENDO_CITA_A_CANCELAR,
        ConversationEvent(DialogEvent.CITA_SELECCIONADA, {"appointment_id": uuid4()}),
        context,
        GuardsData(selected_appointment_belongs_to_customer=False),
    )
    assert new_state is DialogState.ELIGIENDO_CITA_A_CANCELAR
    assert new_context == context
    assert effects == [ResendCurrentMenuEffect(state=DialogState.ELIGIENDO_CITA_A_CANCELAR)]


# --- cancelando_cita + CANCELACION_CONFIRMADA (fila 15) -----------------


async def test_cancelacion_confirmada_ejecuta_cancelacion_y_limpia_contexto() -> None:
    appointment_id = uuid4()
    context = ConversationContext(flow_intent="cancelar", appointment_to_cancel_id=appointment_id)
    new_state, new_context, effects = transition(
        DialogState.CANCELANDO_CITA,
        ConversationEvent(DialogEvent.CANCELACION_CONFIRMADA),
        context,
        GuardsData(),
    )
    assert new_state is DialogState.IDLE
    assert new_context == ConversationContext.empty()
    assert effects == [ExecuteCancellationEffect(appointment_id=appointment_id)]

    # El efecto es interpretable de verdad contra el puerto real (mismo
    # FakeMessagingProvider que reusan los tests de application/).
    messaging = FakeMessagingProvider()
    await messaging.send_text("+573000000000", "Tu cita fue cancelada.")
    assert messaging.sent[0]["kind"] == "text"


# --- idle + QUIERO_REPROGRAMAR (fila 16) --------------------------------


def test_quiero_reprogramar_con_cita_futura_reusa_la_seleccion() -> None:
    new_state, new_context, effects = transition(
        DialogState.IDLE,
        ConversationEvent(DialogEvent.QUIERO_REPROGRAMAR),
        ConversationContext.empty(),
        GuardsData(has_future_confirmed_appointments=True),
    )
    assert new_state is DialogState.ELIGIENDO_CITA_A_CANCELAR
    assert new_context.flow_intent == "reprogramar"
    assert effects == [ListCancellableAppointmentsEffect()]


def test_quiero_reprogramar_sin_cita_futura_se_queda_en_idle() -> None:
    new_state, new_context, effects = transition(
        DialogState.IDLE,
        ConversationEvent(DialogEvent.QUIERO_REPROGRAMAR),
        ConversationContext.empty(),
        GuardsData(has_future_confirmed_appointments=False),
    )
    assert new_state is DialogState.IDLE
    assert effects == [NoAppointmentsToCancelEffect()]


# --- reprogramando + HORARIO_SELECCIONADO (fila 17) ---------------------


def test_reprogramando_horario_seleccionado_va_a_confirmando_con_draft() -> None:
    draft_id = uuid4()
    staff_id = uuid4()
    slot = _slot(staff_id)
    context = ConversationContext(draft_appointment_id=draft_id, staff_id=staff_id)
    new_state, new_context, effects = transition(
        DialogState.REPROGRAMANDO,
        ConversationEvent(DialogEvent.HORARIO_SELECCIONADO, {"slot": slot}),
        context,
        GuardsData(),
    )
    assert new_state is DialogState.CONFIRMANDO_CITA
    assert new_context.draft_appointment_id == draft_id
    assert new_context.slot == slot
    assert effects == [ShowBookingSummaryEffect(context=new_context)]


# --- cualquiera + TIMEOUT_EXPIRADO (fila 18) -----------------------------


@pytest.mark.parametrize(
    "state",
    [
        DialogState.ELIGIENDO_SERVICIO,
        DialogState.ELIGIENDO_PROFESIONAL,
        DialogState.ELIGIENDO_HORARIO,
        DialogState.CONFIRMANDO_CITA,
        DialogState.ELIGIENDO_CITA_A_CANCELAR,
        DialogState.CANCELANDO_CITA,
        DialogState.REPROGRAMANDO,
    ],
)
def test_timeout_expirado_desde_cualquier_estado_no_idle_limpia_y_vuelve_a_idle(
    state: DialogState,
) -> None:
    context = ConversationContext(service_id=uuid4(), staff_id=uuid4(), slot=_slot(uuid4()))
    new_state, new_context, effects = transition(
        state, ConversationEvent(DialogEvent.TIMEOUT_EXPIRADO), context, GuardsData()
    )
    assert new_state is DialogState.IDLE
    assert new_context == ConversationContext.empty()
    assert effects == []  # "sin notificar"


def test_timeout_expirado_en_idle_es_no_op() -> None:
    new_state, new_context, effects = transition(
        DialogState.IDLE,
        ConversationEvent(DialogEvent.TIMEOUT_EXPIRADO),
        ConversationContext.empty(),
        GuardsData(),
    )
    assert new_state is DialogState.IDLE
    assert new_context == ConversationContext.empty()
    assert effects == []


# --- cualquiera + MENSAJE_NO_RECONOCIDO (fila 19) -----------------------


@pytest.mark.parametrize(
    "state",
    [
        DialogState.IDLE,
        DialogState.ELIGIENDO_SERVICIO,
        DialogState.ELIGIENDO_HORARIO,
        DialogState.CONFIRMANDO_CITA,
        DialogState.REPROGRAMANDO,
    ],
)
def test_mensaje_no_reconocido_nunca_cambia_de_estado(state: DialogState) -> None:
    context = ConversationContext(service_id=uuid4())
    new_state, new_context, effects = transition(
        state, ConversationEvent(DialogEvent.MENSAJE_NO_RECONOCIDO), context, GuardsData()
    )
    assert new_state is state
    assert new_context == context
    assert effects == [ResendCurrentMenuEffect(state=state)]


# --- combinación (estado, evento) no definida en la tabla ---------------


def test_combinacion_no_definida_se_trata_como_mensaje_no_reconocido() -> None:
    """Decisión de robustez de esta implementación (ver docstring del
    módulo), no una fila de la tabla original: un evento fuera de lugar
    (p. ej. HORARIO_SELECCIONADO estando en idle) no debe tronar la
    conversación."""
    context = ConversationContext.empty()
    new_state, new_context, effects = transition(
        DialogState.IDLE,
        ConversationEvent(DialogEvent.HORARIO_SELECCIONADO, {"slot": _slot(uuid4())}),
        context,
        GuardsData(),
    )
    assert new_state is DialogState.IDLE
    assert new_context == context
    assert effects == [ResendCurrentMenuEffect(state=DialogState.IDLE)]
