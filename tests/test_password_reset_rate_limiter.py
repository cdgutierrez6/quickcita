"""Hardening: `application/auth_service.py::EmailRateLimiter` — puro
(in-memory, sin DB), probado con tiempo INYECTADO (`now=...`) igual que
`LoginRateLimiter` (ver `tests/test_login_rate_limiter.py`)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from application.auth_service import EmailRateLimiter
from domain.errors import RateLimitExceededError

_T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_allows_attempts_under_the_limit() -> None:
    limiter = EmailRateLimiter(max_attempts=3, window=timedelta(hours=1))
    email = "owner@example.com"

    limiter.check_and_record(email, now=_T0)
    limiter.check_and_record(email, now=_T0)
    limiter.check_and_record(email, now=_T0)  # 3er intento, todavía permitido


def test_blocks_after_max_attempts_within_window() -> None:
    limiter = EmailRateLimiter(max_attempts=3, window=timedelta(hours=1))
    email = "owner@example.com"

    for _ in range(3):
        limiter.check_and_record(email, now=_T0)

    with pytest.raises(RateLimitExceededError):
        limiter.check_and_record(email, now=_T0)


def test_old_attempts_outside_window_do_not_count() -> None:
    limiter = EmailRateLimiter(max_attempts=3, window=timedelta(hours=1))
    email = "owner@example.com"

    for _ in range(3):
        limiter.check_and_record(email, now=_T0)

    later = _T0 + timedelta(hours=1, minutes=1)
    # Los 3 intentos ya están fuera de la ventana -> permite de nuevo.
    limiter.check_and_record(email, now=later)


def test_a_blocked_attempt_is_not_counted_again() -> None:
    """El intento que SÍ excede el límite no debe sumarse al contador —
    de otro modo, seguir llamando `check_and_record` tras el bloqueo
    seguiría acumulando entradas sin límite en el diccionario (memory
    growth), aunque el comportamiento observable (siempre bloqueado)
    sería el mismo."""
    limiter = EmailRateLimiter(max_attempts=2, window=timedelta(hours=1))
    email = "owner@example.com"

    limiter.check_and_record(email, now=_T0)
    limiter.check_and_record(email, now=_T0)
    for _ in range(5):
        with pytest.raises(RateLimitExceededError):
            limiter.check_and_record(email, now=_T0)

    assert len(limiter._attempts[email]) == 2


def test_different_emails_are_independent() -> None:
    limiter = EmailRateLimiter(max_attempts=2, window=timedelta(hours=1))

    limiter.check_and_record("a@example.com", now=_T0)
    limiter.check_and_record("a@example.com", now=_T0)
    with pytest.raises(RateLimitExceededError):
        limiter.check_and_record("a@example.com", now=_T0)

    # b@example.com nunca intentó -> debe seguir permitido.
    limiter.check_and_record("b@example.com", now=_T0)


def test_email_is_normalized_case_and_whitespace_insensitive() -> None:
    limiter = EmailRateLimiter(max_attempts=2, window=timedelta(hours=1))

    limiter.check_and_record("Owner@Example.com", now=_T0)
    limiter.check_and_record("  owner@example.com  ", now=_T0)

    with pytest.raises(RateLimitExceededError):
        limiter.check_and_record("OWNER@EXAMPLE.COM", now=_T0)
