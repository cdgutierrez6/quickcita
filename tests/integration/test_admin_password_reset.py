"""Hardening: `POST /api/v1/auth/password-reset/request|confirm` contra
Postgres real. Cubre los invariantes de seguridad del contrato:

- `request` SIEMPRE responde 202, exista o no el `admin_user` (nunca
  revela existencia) — y si existe, de verdad guarda el token y manda el
  email (mockeado, via monkeypatch de `infrastructure.email`);
- flujo feliz completo: request -> token real en DB -> confirm -> login
  con el password NUEVO funciona -> las sesiones viejas quedan
  invalidadas;
- token expirado / ya usado / inexistente -> 400 genérico, sin distinguir;
- `confirm` nunca revienta ni permite reusar el token tras un confirm
  exitoso;
- (hardening) dos `confirm` concurrentes con el MISMO token: solo uno
  tiene éxito (`.with_for_update()` en `confirm_password_reset`);
- (hardening) el tiempo de respuesta de `request` no depende de si el
  email existe (envío de email desacoplado vía `BackgroundTasks`);
- (hardening) una sola IP probando MUCHOS emails distintos también
  choca con el rate limit (`password_reset_ip_rate_limiter`).
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import application.auth_service as auth_service_module
from application.auth_service import SESSION_COOKIE_NAME
from infrastructure.db.models import AdminSession, PasswordResetToken
from tests.integration.conftest import build_admin_app, seed_business_with_admin

pytestmark = pytest.mark.integration

_PASSWORD = "contraseña-super-segura-123"
_NEW_PASSWORD = "contraseña-nueva-todavia-mas-segura-456"


@pytest.fixture(autouse=True)
def _stub_password_reset_email(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Nunca intenta un SMTP real en tests — reemplaza
    `send_password_reset_email` (ya importado por nombre dentro de
    `application/auth_service.py`, así que se parchea AHÍ, no en
    `infrastructure.email`) por un mock que no lanza. Se devuelve el mock
    para que los tests que quieran verificar la llamada (link/destino)
    puedan inspeccionarlo."""
    mock = MagicMock()
    monkeypatch.setattr(auth_service_module, "send_password_reset_email", mock)
    return mock


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    """`password_reset_rate_limiter`/`password_reset_ip_rate_limiter` son
    singletons de proceso (mismo patrón que `login_rate_limiter`) — sin
    esto, tests que llaman la misma ruta varias veces con el MISMO email
    o la MISMA IP (TestClient siempre usa la misma IP simulada, ver
    `test_request_is_rate_limited_per_ip_across_different_emails`)
    podrían chocar entre sí con un 429 inesperado al correr toda la
    suite en el mismo proceso."""
    auth_service_module.password_reset_rate_limiter._attempts.clear()
    auth_service_module.password_reset_ip_rate_limiter._attempts.clear()


def _login(client: TestClient, email: str, password: str):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


async def test_request_returns_202_for_existing_email_and_creates_a_token(
    session_factory: async_sessionmaker, _stub_password_reset_email: MagicMock
) -> None:
    _business_id, admin_user_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/password-reset/request", json={"email": email}
        )

    assert response.status_code == 202

    async with session_factory() as session:
        result = await session.execute(
            select(PasswordResetToken).where(
                PasswordResetToken.admin_user_id == admin_user_id
            )
        )
        token_row = result.scalar_one()
        assert token_row.used_at is None
        assert token_row.expires_at > datetime.now(timezone.utc)

    _stub_password_reset_email.assert_called_once()
    call_kwargs = _stub_password_reset_email.call_args.kwargs
    assert call_kwargs["to_email"] == email
    assert "/reset-password?token=" in call_kwargs["reset_link"]


async def test_request_returns_the_same_202_for_a_nonexistent_email_and_touches_nothing(
    session_factory: async_sessionmaker, _stub_password_reset_email: MagicMock
) -> None:
    app = build_admin_app(session_factory)

    async def _count_tokens() -> int:
        async with session_factory() as session:
            result = await session.execute(select(PasswordResetToken))
            return len(result.scalars().all())

    # Delta antes/después, no "la tabla está vacía" — este test corre en
    # el MISMO cluster Postgres desechable que el resto de la suite (ver
    # tests/integration/conftest.py), que ya puede tener filas de OTROS
    # tests que corrieron antes en este proceso.
    before = await _count_tokens()

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/password-reset/request",
            json={"email": f"no-existe-{uuid.uuid4()}@example.com"},
        )

    assert response.status_code == 202
    _stub_password_reset_email.assert_not_called()
    assert await _count_tokens() == before


async def test_full_happy_path_request_then_confirm_then_login_with_new_password(
    session_factory: async_sessionmaker,
) -> None:
    """Flujo feliz completo: request -> token real en DB -> confirm ->
    login con el password NUEVO funciona -> las sesiones viejas quedan
    invalidadas."""
    business_id, admin_user_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        # 0) login ANTES del reset -> crea una sesión que debe morir
        #    cuando el reset se confirme.
        old_login = _login(client, email, _PASSWORD)
        assert old_login.status_code == 200
        old_token = old_login.cookies[SESSION_COOKIE_NAME]

        # 1) request
        request_response = client.post(
            "/api/v1/auth/password-reset/request", json={"email": email}
        )
        assert request_response.status_code == 202

    async with session_factory() as session:
        result = await session.execute(
            select(PasswordResetToken).where(
                PasswordResetToken.admin_user_id == admin_user_id
            )
        )
        token_row = result.scalar_one()

    # El token CRUDO solo existió en el argumento que recibió el mock de
    # email (ver test de arriba) — para este test de integración completo,
    # generamos uno nosotros mismos y sobreescribimos el hash guardado,
    # simulando "el usuario hizo click en el link real" sin depender de
    # inspeccionar el mock (mantiene este test independiente de CÓMO se
    # manda el email).
    raw_token = secrets.token_urlsafe(32)
    async with session_factory() as session:
        row = await session.get(PasswordResetToken, token_row.id)
        row.token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        await session.commit()

    with TestClient(app) as client:
        # 2) confirm
        confirm_response = client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": raw_token, "new_password": _NEW_PASSWORD},
        )
        assert confirm_response.status_code == 204

        # 3) login con el password VIEJO ya no funciona.
        old_password_login = _login(client, email, _PASSWORD)
        assert old_password_login.status_code == 401

        # 4) login con el password NUEVO funciona.
        new_password_login = _login(client, email, _NEW_PASSWORD)
        assert new_password_login.status_code == 200

        # 5) la sesión VIEJA (de antes del reset) ya no es válida.
        me_with_old_session = client.get(
            "/api/v1/auth/me", cookies={SESSION_COOKIE_NAME: old_token}
        )
        assert me_with_old_session.status_code == 401

    async with session_factory() as session:
        remaining_sessions = await session.execute(
            select(AdminSession).where(AdminSession.admin_user_id == admin_user_id)
        )
        # Las sesiones de ANTES del reset se borraron. La del login NUEVO
        # (paso 4, después del reset) es la única que puede quedar viva.
        session_count = len(remaining_sessions.scalars().all())
        assert session_count <= 1

    async with session_factory() as session:
        used_token = await session.get(PasswordResetToken, token_row.id)
        assert used_token.used_at is not None


async def test_confirm_rejects_an_expired_token(session_factory: async_sessionmaker) -> None:
    _business_id, admin_user_id, _email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    raw_token = secrets.token_urlsafe(32)
    async with session_factory() as session:
        session.add(
            PasswordResetToken(
                admin_user_id=admin_user_id,
                token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            )
        )
        await session.commit()

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": raw_token, "new_password": _NEW_PASSWORD},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "invalid_reset_token"


async def test_confirm_rejects_an_already_used_token(session_factory: async_sessionmaker) -> None:
    """Hardening clave: un token usado exitosamente NO puede reusarse,
    incluso dentro de su TTL todavía vigente."""
    _business_id, admin_user_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    raw_token = secrets.token_urlsafe(32)
    async with session_factory() as session:
        session.add(
            PasswordResetToken(
                admin_user_id=admin_user_id,
                token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )
        await session.commit()

    with TestClient(app) as client:
        first_confirm = client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": raw_token, "new_password": _NEW_PASSWORD},
        )
        assert first_confirm.status_code == 204

        second_confirm = client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": raw_token, "new_password": "otra-contraseña-distinta-789"},
        )

    assert second_confirm.status_code == 400
    assert second_confirm.json()["detail"] == "invalid_reset_token"

    # El password del primer confirm sigue siendo el vigente — el segundo
    # intento (rechazado) no debe haber cambiado nada.
    with TestClient(app) as client:
        login_with_first_new_password = _login(client, email, _NEW_PASSWORD)
    assert login_with_first_new_password.status_code == 200


async def test_confirm_rejects_a_token_that_never_existed(
    session_factory: async_sessionmaker,
) -> None:
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": secrets.token_urlsafe(32), "new_password": _NEW_PASSWORD},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "invalid_reset_token"


async def test_request_is_rate_limited_per_email(
    session_factory: async_sessionmaker, _stub_password_reset_email: MagicMock
) -> None:
    """El rate limit es por EMAIL, sin distinguir si existe — se prueba
    con un email inexistente a propósito, para confirmar que el límite
    se aplica ANTES/INDEPENDIENTE de la existencia (ver docstring de
    `EmailRateLimiter.check_and_record`)."""
    app = build_admin_app(session_factory)
    email = f"spam-target-{uuid.uuid4()}@example.com"

    with TestClient(app) as client:
        last_response = None
        for _ in range(6):  # max_attempts=5 en el limiter default
            last_response = client.post(
                "/api/v1/auth/password-reset/request", json={"email": email}
            )

    assert last_response.status_code == 429
    assert last_response.json()["detail"] == "too_many_attempts"


async def test_request_is_rate_limited_per_ip_across_different_emails(
    session_factory: async_sessionmaker, _stub_password_reset_email: MagicMock
) -> None:
    """Hardening (MEDIO/seguridad): `password_reset_rate_limiter` (por
    email) NUNCA se agota si cada intento usa un email DISTINTO — una
    sola IP podía escanear/enumerar la base completa de `admin_users`
    probando uno tras otro sin chocar jamás contra ese límite.
    `password_reset_ip_rate_limiter` (nuevo) agrupa por IP sin importar
    el email — `TestClient` simula siempre la MISMA IP del cliente, así
    que repetir la request con un email NUEVO cada vez reproduce
    exactamente ese escenario."""
    app = build_admin_app(session_factory)

    with TestClient(app) as client:
        last_response = None
        for _ in range(21):  # max_attempts=20 en password_reset_ip_rate_limiter
            last_response = client.post(
                "/api/v1/auth/password-reset/request",
                json={"email": f"victima-{uuid.uuid4()}@example.com"},
            )

    assert last_response.status_code == 429
    assert last_response.json()["detail"] == "too_many_attempts"


async def test_concurrent_confirm_with_the_same_token_only_one_succeeds(
    session_factory: async_sessionmaker,
) -> None:
    """Hardening (MAYOR): `confirm_password_reset` no tenía
    `.with_for_update()` en el SELECT del token — mismo patrón TOCTOU ya
    cerrado en `staff_service.py`/`services_catalog_service.py`, olvidado
    aquí. Dos requests HTTP REALMENTE concurrentes (vía
    `httpx.AsyncClient` + `ASGITransport`, en el MISMO event loop —
    `asyncio.gather` sobre dos `client.post()` corre ambas corrutinas
    entrelazadas de verdad, no una tras otra) con el MISMO token raw:
    sin el lock, las dos podían leer `used_at=None` al mismo tiempo y
    las DOS terminaban con 204, dejando el password en un estado
    ambiguo. Con el lock, exactamente una debe tener éxito (204) y la
    otra debe chocar con el token ya usado (400)."""
    _business_id, admin_user_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    raw_token = secrets.token_urlsafe(32)
    async with session_factory() as session:
        session.add(
            PasswordResetToken(
                admin_user_id=admin_user_id,
                token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )
        await session.commit()

    password_a = "contraseña-concurrente-aaa-111"
    password_b = "contraseña-concurrente-bbb-222"

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response_a, response_b = await asyncio.gather(
            client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": raw_token, "new_password": password_a},
            ),
            client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": raw_token, "new_password": password_b},
            ),
        )

    statuses = sorted((response_a.status_code, response_b.status_code))
    assert statuses == [204, 400], (
        f"exactamente una confirmación concurrente con el MISMO token debe "
        f"tener éxito y la otra debe chocar con el token ya usado — "
        f"obtuve {response_a.status_code!r} y {response_b.status_code!r}. "
        f"Si las dos son 204, el `.with_for_update()` no está haciendo su "
        f"trabajo (TOCTOU real)."
    )

    # Exactamente 1 password change aplicado — el que "ganó" la carrera
    # (ambigüedad en CUÁL gana, pero nunca en que haya exactamente uno).
    winning_password = password_a if response_a.status_code == 204 else password_b
    losing_password = password_b if response_a.status_code == 204 else password_a

    with TestClient(app) as client:
        login_with_winner = client.post(
            "/api/v1/auth/login", json={"email": email, "password": winning_password}
        )
        login_with_loser = client.post(
            "/api/v1/auth/login", json={"email": email, "password": losing_password}
        )
    assert login_with_winner.status_code == 200
    assert login_with_loser.status_code == 401

    # Exactamente 1 token, y queda marcado usado — no dos filas, no
    # `used_at` sin setear.
    async with session_factory() as session:
        result = await session.execute(
            select(PasswordResetToken).where(PasswordResetToken.admin_user_id == admin_user_id)
        )
        rows = result.scalars().all()
    assert len(rows) == 1
    assert rows[0].used_at is not None


async def test_the_http_response_is_sent_before_the_background_email_delivery_runs(
    session_factory: async_sessionmaker, _stub_password_reset_email: MagicMock
) -> None:
    """Hardening (MEDIO/seguridad): antes, el envío del email corría
    DENTRO del ciclo request/response (`await asyncio.to_thread(...)`) —
    el 202 solo salía DESPUÉS de que el envío se resolviera (hasta 10s
    reales de SMTP) cuando el email existía, y de inmediato cuando no.
    Esa diferencia de LATENCIA es en sí misma un canal de timing que
    delata la existencia de la cuenta. Con `BackgroundTasks`, el envío
    corre DESPUÉS de que la respuesta ya se mandó.

    Se invoca el ASGI app directo (sin TestClient/httpx, que en este
    stack esperan a que TODO el turno — incluidos los background tasks —
    termine antes de devolver el control, colapsando exactamente la
    distinción que este test necesita observar) y se compara, con
    timestamps reales de los propios mensajes ASGI, CUÁNDO terminó de
    enviarse el cuerpo de la respuesta contra CUÁNDO arrancó el envío del
    email — la respuesta debe terminar primero."""
    _business_id, _admin_id, email = await seed_business_with_admin(
        session_factory, password=_PASSWORD
    )
    app = build_admin_app(session_factory)

    email_send_started_at: list[float] = []
    _stub_password_reset_email.side_effect = lambda **_kwargs: email_send_started_at.append(
        time.monotonic()
    )

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/password-reset/request",
        "headers": [(b"content-type", b"application/json")],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
        "http_version": "1.1",
        "root_path": "",
    }
    body = f'{{"email": "{email}"}}'.encode()
    body_already_sent = False

    async def receive() -> dict:
        nonlocal body_already_sent
        if not body_already_sent:
            body_already_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    status_codes: list[int] = []
    response_finished_at: list[float] = []
    # Snapshot DISCRETO (cuántos envíos ya corrieron) tomado DESDE DENTRO
    # del propio callback `send` en el instante exacto en que el cuerpo
    # de la respuesta termina de mandarse — más robusto que comparar dos
    # timestamps de `time.monotonic()` por fuera (que podrían caer en el
    # mismo tick de reloj y volver la comparación `<=` ciega al orden
    # real de los eventos).
    emails_sent_by_response_finish: list[int] = []

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            status_codes.append(message["status"])
        elif message["type"] == "http.response.body" and not message.get("more_body", False):
            emails_sent_by_response_finish.append(len(email_send_started_at))
            response_finished_at.append(time.monotonic())

    await app(scope, receive, send)

    assert status_codes == [202]
    assert len(response_finished_at) == 1
    assert emails_sent_by_response_finish == [0], (
        "en el instante en que el cuerpo del 202 terminó de enviarse, el "
        "envío de email YA había arrancado -- volvió a correr dentro del "
        "ciclo request/response (el bug original que este fix cierra), en "
        "vez de después, vía BackgroundTasks."
    )
    assert len(email_send_started_at) == 1, "el envío de email debía correr exactamente una vez"
