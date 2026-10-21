"""Hardening: `application/auth_service.py::EmailRateLimiter` +
`IpRateLimiter` — puros (in-memory, sin DB), probados con tiempo
INYECTADO (`now=...`) igual que `LoginRateLimiter` (ver
`tests/test_login_rate_limiter.py`)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from application.auth_service import EmailRateLimiter, IpRateLimiter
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


# --------------------------------------------------------------------- #
# IpRateLimiter — hardening MEDIO: cierra el gap de `EmailRateLimiter`
# (una IP que reparte sus intentos entre MUCHOS emails distintos nunca
# agota el límite por-email, porque cada email nuevo empieza su propio
# contador en cero).
# --------------------------------------------------------------------- #


def test_ip_limiter_allows_attempts_under_the_limit() -> None:
    limiter = IpRateLimiter(max_attempts=3, window=timedelta(hours=1))
    ip = "203.0.113.5"

    limiter.check_and_record(ip, now=_T0)
    limiter.check_and_record(ip, now=_T0)
    limiter.check_and_record(ip, now=_T0)  # 3er intento, todavía permitido


def test_ip_limiter_blocks_after_max_attempts_within_window() -> None:
    limiter = IpRateLimiter(max_attempts=3, window=timedelta(hours=1))
    ip = "203.0.113.5"

    for _ in range(3):
        limiter.check_and_record(ip, now=_T0)

    with pytest.raises(RateLimitExceededError):
        limiter.check_and_record(ip, now=_T0)


def test_ip_limiter_old_attempts_outside_window_do_not_count() -> None:
    limiter = IpRateLimiter(max_attempts=3, window=timedelta(hours=1))
    ip = "203.0.113.5"

    for _ in range(3):
        limiter.check_and_record(ip, now=_T0)

    later = _T0 + timedelta(hours=1, minutes=1)
    limiter.check_and_record(ip, now=later)


def test_ip_limiter_blocks_an_attacker_rotating_through_many_different_emails() -> None:
    """El escenario real que `EmailRateLimiter` por sí solo no cierra:
    una sola IP probando un email DISTINTO en cada intento -- el límite
    por-email nunca se agota (cada email es nuevo), pero el de IP sí,
    porque agrupa por IP sin importar a qué email apuntó cada intento."""
    email_limiter = EmailRateLimiter(max_attempts=5, window=timedelta(hours=1))
    ip_limiter = IpRateLimiter(max_attempts=3, window=timedelta(hours=1))
    attacker_ip = "203.0.113.5"

    for i in range(3):
        email_limiter.check_and_record(f"victima-{i}@example.com", now=_T0)
        ip_limiter.check_and_record(attacker_ip, now=_T0)

    # El 4to email es NUEVO -> el limiter por-email lo deja pasar sin
    # problema (nunca vio ese email antes).
    email_limiter.check_and_record("victima-nueva@example.com", now=_T0)

    # Pero el limiter por-IP ya vio 3 intentos de ESTA IP -> bloquea el
    # 4to, sin importar que cada uno haya apuntado a un email distinto.
    with pytest.raises(RateLimitExceededError):
        ip_limiter.check_and_record(attacker_ip, now=_T0)


def test_ip_limiter_a_blocked_attempt_is_not_counted_again() -> None:
    limiter = IpRateLimiter(max_attempts=2, window=timedelta(hours=1))
    ip = "203.0.113.5"

    limiter.check_and_record(ip, now=_T0)
    limiter.check_and_record(ip, now=_T0)
    for _ in range(5):
        with pytest.raises(RateLimitExceededError):
            limiter.check_and_record(ip, now=_T0)

    assert len(limiter._attempts[ip]) == 2


def test_different_ips_are_independent() -> None:
    limiter = IpRateLimiter(max_attempts=2, window=timedelta(hours=1))

    limiter.check_and_record("203.0.113.5", now=_T0)
    limiter.check_and_record("203.0.113.5", now=_T0)
    with pytest.raises(RateLimitExceededError):
        limiter.check_and_record("203.0.113.5", now=_T0)

    # Una IP distinta nunca intentó -> debe seguir permitida.
    limiter.check_and_record("203.0.113.9", now=_T0)
