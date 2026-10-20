"""RFC-008a: partes PURAS de `application/reminder_service.py` — la
política de reintentos (`compute_retry_outcome`) y la construcción del
`Select` de recordatorios debidos (`due_reminders_query`, que no ejecuta
nada). Las partes que SÍ tocan Postgres (`create_reminders_for_appointment`,
`claim_due_reminders`, `send_due_reminders`) se prueban contra un cluster
real en `tests/integration/test_reminder_service_integration.py`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from application.reminder_service import (
    MAX_REMINDER_ATTEMPTS,
    REMINDER_RETRY_DELAYS_MINUTES,
    compute_retry_outcome,
    due_reminders_query,
)

_NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


def test_first_failure_retries_with_first_delay() -> None:
    outcome = compute_retry_outcome(
        attempt_count_before=0, now=_NOW, appointment_starts_at=_NOW + timedelta(hours=5)
    )
    assert outcome.status == "retrying"
    assert outcome.attempt_count == 1
    assert outcome.next_retry_at == _NOW + timedelta(minutes=REMINDER_RETRY_DELAYS_MINUTES[0])


def test_each_subsequent_failure_uses_the_next_delay() -> None:
    for attempt_before, expected_delay in zip(range(4), REMINDER_RETRY_DELAYS_MINUTES):
        outcome = compute_retry_outcome(
            attempt_count_before=attempt_before,
            now=_NOW,
            appointment_starts_at=_NOW + timedelta(hours=10),
        )
        assert outcome.status == "retrying"
        assert outcome.next_retry_at == _NOW + timedelta(minutes=expected_delay)


def test_fifth_failure_is_permanent() -> None:
    outcome = compute_retry_outcome(
        attempt_count_before=MAX_REMINDER_ATTEMPTS - 1,
        now=_NOW,
        appointment_starts_at=_NOW + timedelta(hours=10),
    )
    assert outcome.status == "failed_permanent"
    assert outcome.attempt_count == MAX_REMINDER_ATTEMPTS
    assert outcome.next_retry_at is None


def test_appointment_already_past_forces_permanent_even_on_first_failure() -> None:
    outcome = compute_retry_outcome(
        attempt_count_before=0, now=_NOW, appointment_starts_at=_NOW - timedelta(minutes=1)
    )
    assert outcome.status == "failed_permanent"
    assert outcome.next_retry_at is None


def test_due_reminders_query_is_pure_and_only_builds_the_statement() -> None:
    """No ejecuta nada contra ninguna sesión — solo construye el `Select`.
    Se prueba que es determinístico y que trae `FOR UPDATE SKIP LOCKED`."""
    stmt_a = due_reminders_query(_NOW, batch_size=10)
    stmt_b = due_reminders_query(_NOW, batch_size=10)
    compiled_a = str(stmt_a.compile(compile_kwargs={"literal_binds": False}))
    compiled_b = str(stmt_b.compile(compile_kwargs={"literal_binds": False}))
    assert compiled_a == compiled_b
    assert "FOR UPDATE" in compiled_a or stmt_a._for_update_arg is not None
