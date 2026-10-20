"""RFC-009 + hardening: `application/auth_service.py::LoginRateLimiter` — puro
(in-memory, sin DB), así que se prueba con tiempo INYECTADO (`now=...`) en
vez de `time.sleep` real.

Cubre DOS invariantes frágiles:
1. El contador original `ip:email`: tras `max_attempts` fallos dentro de la
   ventana, `check()` debe bloquear; fuera de la ventana (o tras un éxito
   que llama `reset()`), debe volver a permitir.
2. El contador NUEVO solo-`email` (hardening): un atacante que ROTA de IP
   en cada intento ya NO puede evadir el bloqueo indefinidamente — una vez
   agotado `email_only_max_attempts` fallos acumulados para ese email (sin
   importar cuántas IPs distintas los produjeron), `check()` debe bloquear
   incluso con una IP nueva que nunca falló antes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from application.auth_service import LoginRateLimiter, rate_limit_key
from domain.errors import RateLimitExceededError

_T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
_EMAIL = "owner@example.com"


def test_allows_attempts_under_the_limit() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window=timedelta(minutes=15))
    key = "1.2.3.4:owner@example.com"

    limiter.check(key, email=_EMAIL, now=_T0)
    limiter.record_failure(key, email=_EMAIL, now=_T0)
    limiter.check(key, email=_EMAIL, now=_T0)
    limiter.record_failure(key, email=_EMAIL, now=_T0)
    # 2 fallos registrados, max_attempts=3 -> todavía debe permitir.
    limiter.check(key, email=_EMAIL, now=_T0)


def test_blocks_after_max_attempts_within_window() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window=timedelta(minutes=15))
    key = "1.2.3.4:owner@example.com"

    for _ in range(3):
        limiter.record_failure(key, email=_EMAIL, now=_T0)

    with pytest.raises(RateLimitExceededError):
        limiter.check(key, email=_EMAIL, now=_T0)


def test_old_failures_outside_window_do_not_count() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window=timedelta(minutes=15))
    key = "1.2.3.4:owner@example.com"

    for _ in range(3):
        limiter.record_failure(key, email=_EMAIL, now=_T0)

    later = _T0 + timedelta(minutes=16)
    # Los 3 fallos ya están fuera de la ventana de 15 minutos -> permite de nuevo.
    limiter.check(key, email=_EMAIL, now=later)


def test_reset_clears_failures_after_successful_login() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window=timedelta(minutes=15))
    key = "1.2.3.4:owner@example.com"

    for _ in range(3):
        limiter.record_failure(key, email=_EMAIL, now=_T0)
    limiter.reset(key, email=_EMAIL)

    # Sin el reset, este check reventaría con RateLimitExceededError.
    limiter.check(key, email=_EMAIL, now=_T0)


def test_different_keys_are_independent() -> None:
    limiter = LoginRateLimiter(max_attempts=2, window=timedelta(minutes=15))
    key_a = "1.2.3.4:a@example.com"
    key_b = "5.6.7.8:b@example.com"

    limiter.record_failure(key_a, email="a@example.com", now=_T0)
    limiter.record_failure(key_a, email="a@example.com", now=_T0)
    with pytest.raises(RateLimitExceededError):
        limiter.check(key_a, email="a@example.com", now=_T0)

    # key_b nunca falló -> debe seguir permitido.
    limiter.check(key_b, email="b@example.com", now=_T0)


# --------------------------------------------------------------------- #
# Hardening: contador #2 solo-email — cierra el gap de IP rotada.
# --------------------------------------------------------------------- #


def test_rotating_ip_no_longer_evades_the_email_only_counter() -> None:
    """El bug que este test cierra: antes, cada IP nueva contra el mismo
    email empezaba su propio contador `ip:email` en cero, así que un
    atacante con un pool de IPs nunca activaba el bloqueo sin importar
    cuántas contraseñas probara. Con el contador #2 (solo-email, umbral más
    laxo pero real), los fallos se acumulan SIN IMPORTAR la IP — tras
    agotarlo, incluso una IP COMPLETAMENTE NUEVA (que nunca falló) queda
    bloqueada para ese email."""
    limiter = LoginRateLimiter(
        max_attempts=3,
        window=timedelta(minutes=15),
        email_only_max_attempts=5,
        email_only_window=timedelta(hours=1),
    )

    # 5 fallos, cada uno desde una IP DISTINTA -> el contador ip:email nunca
    # llega a 3 para ninguna key individual (cada IP solo falla una vez),
    # así que solo el contador #2 puede explicar el bloqueo subsiguiente.
    for i in range(5):
        ip = f"10.0.0.{i}"
        key = rate_limit_key(client_ip=ip, email=_EMAIL)
        limiter.check(key, email=_EMAIL, now=_T0)  # cada IP individual sigue permitida
        limiter.record_failure(key, email=_EMAIL, now=_T0)

    # Sexta IP, NUNCA vista antes -> su propio contador ip:email está en
    # cero, pero el contador solo-email ya tiene 5 fallos acumulados.
    fresh_ip_key = rate_limit_key(client_ip="10.0.0.99", email=_EMAIL)
    with pytest.raises(RateLimitExceededError):
        limiter.check(fresh_ip_key, email=_EMAIL, now=_T0)


def test_email_only_counter_has_a_separate_higher_threshold_than_ip_email() -> None:
    """El contador solo-email es MÁS LAXO a propósito (un negocio real con
    varios empleados equivocando la contraseña desde IPs distintas no debe
    bloquearse tan agresivo como el contador ip:email) — pero sigue siendo
    un límite REAL, no infinito."""
    limiter = LoginRateLimiter(
        max_attempts=3,
        window=timedelta(minutes=15),
        email_only_max_attempts=5,
        email_only_window=timedelta(hours=1),
    )

    # 4 fallos desde 4 IPs distintas -> bajo el umbral solo-email (5) ->
    # una quinta IP nueva todavía debe poder intentar.
    for i in range(4):
        key = rate_limit_key(client_ip=f"10.0.1.{i}", email=_EMAIL)
        limiter.record_failure(key, email=_EMAIL, now=_T0)

    fifth_ip_key = rate_limit_key(client_ip="10.0.1.99", email=_EMAIL)
    limiter.check(fifth_ip_key, email=_EMAIL, now=_T0)  # todavía permitido (4 < 5)


def test_email_only_counter_is_independent_per_email() -> None:
    """El contador solo-email no debe mezclar emails distintos — un
    atacante rotando IP contra `victim_a` nunca debe bloquear a
    `victim_b`."""
    limiter = LoginRateLimiter(
        max_attempts=3,
        window=timedelta(minutes=15),
        email_only_max_attempts=3,
        email_only_window=timedelta(hours=1),
    )

    for i in range(3):
        key = rate_limit_key(client_ip=f"10.0.2.{i}", email="victim_a@example.com")
        limiter.record_failure(key, email="victim_a@example.com", now=_T0)

    blocked_key = rate_limit_key(client_ip="10.0.2.99", email="victim_a@example.com")
    with pytest.raises(RateLimitExceededError):
        limiter.check(blocked_key, email="victim_a@example.com", now=_T0)

    # victim_b nunca falló -> su contador solo-email sigue en cero.
    other_key = rate_limit_key(client_ip="10.0.2.1", email="victim_b@example.com")
    limiter.check(other_key, email="victim_b@example.com", now=_T0)


def test_reset_clears_both_counters() -> None:
    """`reset()` (tras login exitoso) debe limpiar AMBOS contadores, no
    solo el ip:email — de otro modo un admin que por fin acertó su
    contraseña desde una IP nueva seguiría bloqueado por fallos viejos
    acumulados en el contador solo-email."""
    limiter = LoginRateLimiter(
        max_attempts=10,
        window=timedelta(minutes=15),
        email_only_max_attempts=3,
        email_only_window=timedelta(hours=1),
    )

    for i in range(3):
        key = rate_limit_key(client_ip=f"10.0.3.{i}", email=_EMAIL)
        limiter.record_failure(key, email=_EMAIL, now=_T0)

    # Login exitoso desde una IP nueva -> reset() limpia el contador
    # solo-email también.
    success_key = rate_limit_key(client_ip="10.0.3.50", email=_EMAIL)
    limiter.reset(success_key, email=_EMAIL)

    fresh_key = rate_limit_key(client_ip="10.0.3.100", email=_EMAIL)
    limiter.check(fresh_key, email=_EMAIL, now=_T0)  # sin el reset, esto bloquearía
