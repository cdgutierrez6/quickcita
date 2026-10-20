"""RFC-009: `application/auth_service.py::LoginRateLimiter` — puro
(in-memory, sin DB), así que se prueba con tiempo INYECTADO (`now=...`) en
vez de `time.sleep` real. Cubre el invariante frágil real: tras
`max_attempts` fallos dentro de la ventana, `check()` debe bloquear; fuera
de la ventana (o tras un éxito que llama `reset()`), debe volver a
permitir.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from application.auth_service import LoginRateLimiter
from domain.errors import RateLimitExceededError

_T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_allows_attempts_under_the_limit() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window=timedelta(minutes=15))
    key = "1.2.3.4:owner@example.com"

    limiter.check(key, now=_T0)
    limiter.record_failure(key, now=_T0)
    limiter.check(key, now=_T0)
    limiter.record_failure(key, now=_T0)
    # 2 fallos registrados, max_attempts=3 -> todavía debe permitir.
    limiter.check(key, now=_T0)


def test_blocks_after_max_attempts_within_window() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window=timedelta(minutes=15))
    key = "1.2.3.4:owner@example.com"

    for _ in range(3):
        limiter.record_failure(key, now=_T0)

    with pytest.raises(RateLimitExceededError):
        limiter.check(key, now=_T0)


def test_old_failures_outside_window_do_not_count() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window=timedelta(minutes=15))
    key = "1.2.3.4:owner@example.com"

    for _ in range(3):
        limiter.record_failure(key, now=_T0)

    later = _T0 + timedelta(minutes=16)
    # Los 3 fallos ya están fuera de la ventana de 15 minutos -> permite de nuevo.
    limiter.check(key, now=later)


def test_reset_clears_failures_after_successful_login() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window=timedelta(minutes=15))
    key = "1.2.3.4:owner@example.com"

    for _ in range(3):
        limiter.record_failure(key, now=_T0)
    limiter.reset(key)

    # Sin el reset, este check reventaría con RateLimitExceededError.
    limiter.check(key, now=_T0)


def test_different_keys_are_independent() -> None:
    limiter = LoginRateLimiter(max_attempts=2, window=timedelta(minutes=15))
    key_a = "1.2.3.4:a@example.com"
    key_b = "5.6.7.8:b@example.com"

    limiter.record_failure(key_a, now=_T0)
    limiter.record_failure(key_a, now=_T0)
    with pytest.raises(RateLimitExceededError):
        limiter.check(key_a, now=_T0)

    # key_b nunca falló -> debe seguir permitido.
    limiter.check(key_b, now=_T0)
