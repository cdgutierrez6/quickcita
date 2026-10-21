"""FastAPI app factory.

Topología de procesos (decisión de negocio #1, ya tomada): el cron de
reconciliación y el worker de recordatorios corren en el MISMO proceso que
esta API para v1 (greenfield, bajo volumen). Ese scheduler se añade en una
iteración posterior de este archivo (p. ej. con un lifespan de FastAPI que
arranque un task en background) — no se improvisa aquí todavía (RFC-008b).
"""

from __future__ import annotations

import logging

from fastapi import FastAPI
from sqlalchemy import text
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

# Importar settings aquí dispara el fail-fast de configuración (incluyendo
# QUICKCITA_MASTER_KEY) en el momento en que se crea la app, no en el primer
# request.
from app.config import settings
from infrastructure.db.session import engine
from infrastructure.logging_config import configure_json_logging
from interfaces.http.admin.appointments_router import router as admin_appointments_router
from interfaces.http.admin.auth_router import router as admin_auth_router
from interfaces.http.admin.reminders_router import router as admin_reminders_router
from interfaces.http.admin.services_router import router as admin_services_router
from interfaces.http.admin.staff_router import router as admin_staff_router
from interfaces.http.webhooks.calcom_webhook import router as calcom_webhook_router
from interfaces.http.webhooks.whatsapp_webhook import router as whatsapp_webhook_router
from middleware.security_headers import SecurityHeadersMiddleware

logger = logging.getLogger("quickcita.app")

# Hardening: entornos donde NO se envía Strict-Transport-Security (ver
# middleware/security_headers.py) porque corren sobre HTTP sin TLS —
# "development" es el default real de `settings.environment` (ver
# app/config.py y .env.example); "dev"/"local"/"test" se aceptan también
# por si algún entorno futuro usa otro de esos nombres equivalentes.
_NON_TLS_ENVIRONMENTS = frozenset({"development", "dev", "local", "test"})


def create_app() -> FastAPI:
    configure_json_logging()

    app = FastAPI(
        title="QuickCita API",
        version="0.1.0",
    )

    # Hallazgo del juez (RFC-009): sin esto, `request.client.host` detrás
    # de Traefik (reverse proxy del VPS, ya decidido en la arquitectura del
    # portafolio) SIEMPRE es la IP del proxy, nunca la del cliente real —
    # `interfaces/http/admin/auth_router.py::_client_ip` alimenta
    # directamente la clave del rate limiter de login con ese valor
    # (`LoginRateLimiter`). `trusted_hosts` viene de
    # `settings.trusted_proxy_hosts` (ver `app/config.py`): default vacío
    # == no confiar en NADA, el middleware queda como no-op hasta que se
    # configure explícitamente con la IP real de Traefik en producción
    # (ver README -> "Gaps abiertos de RFC-009").
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxy_hosts)

    @app.get("/health", tags=["infra"])
    async def health() -> dict[str, str]:
        """Liveness + chequeo real de conexión a DB (RFC-011) — antes era
        un "ok" estático que nunca podía fallar; ahora hace un `SELECT 1`
        real contra Postgres. Si la DB no responde, devuelve
        `status: "degraded"` en vez de reventar con un 500 sin contexto."""
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            db_status = "ok"
        except Exception as exc:  # noqa: BLE001 — cualquier fallo de DB es "degraded", el detalle va al log.
            logger.error("health_check_db_failed", extra={"error": str(exc)})
            db_status = "error"

        return {
            "status": "ok" if db_status == "ok" else "degraded",
            "environment": settings.environment,
            "database": db_status,
        }

    app.include_router(calcom_webhook_router)
    app.include_router(whatsapp_webhook_router)

    # RFC-009: API admin que consume el panel Next.js (futuro) — montada
    # siempre (a diferencia del router de onboarding de abajo, que es
    # interno y requiere flag+key explícitos). Cada router scopea TODO por
    # business_id de la sesión vía require_session, nunca por un id que
    # mande el cliente.
    app.include_router(admin_auth_router)
    app.include_router(admin_services_router)
    app.include_router(admin_staff_router)
    app.include_router(admin_appointments_router)
    app.include_router(admin_reminders_router)

    if settings.internal_api_enabled:
        # Fail-fast: pedir habilitar el router de onboarding sin configurar
        # la clave que lo protege dejaría un endpoint que crea admin_users
        # efectivamente abierto (require_internal_api_key siempre lo
        # rechazaría con 401, pero habilitar el flag sin clave es
        # casi con certeza un error de configuración, no una decisión
        # deliberada de "quiero que nadie pueda usarlo nunca").
        if not settings.quickcita_internal_api_key:
            raise RuntimeError(
                "internal_api_enabled=True pero quickcita_internal_api_key no está "
                "configurada. Configúrala antes de habilitar el router de onboarding."
            )
        from interfaces.http.internal.onboarding_router import router as onboarding_router

        app.include_router(onboarding_router)
        logger.info("internal_onboarding_router_montado")
    else:
        logger.info("internal_onboarding_router_no_montado")

    return app


# Hardening (hallazgo del security-auditor, MEDIO): `SecurityHeadersMiddleware`
# ya NO se registra con `app.add_middleware(...)` dentro de `create_app()`.
# Verificado empíricamente en esta sesión: Starlette monta
# `ServerErrorMiddleware` (el que convierte cualquier excepción NO
# manejada en un 500) como la capa MÁS EXTERNA de TODO lo que se agrega
# con `add_middleware`, así que un 500 real nunca llegaba a pasar por los
# headers de seguridad — solo las respuestas normales (200/4xx) los
# tenían. La app se envuelve POR FUERA en su lugar: así
# `SecurityHeadersMiddleware` queda FUERA de `ServerErrorMiddleware` y ve
# (y decora) CUALQUIER respuesta, incluida un 500 sin manejar. `app` deja
# de ser una instancia de `FastAPI` (pasa a ser el ASGI callable que
# produce este wrapper) — sigue siendo válido para `uvicorn app.main:app`
# (solo necesita un ASGI3 callable) y para `TestClient(app_main.app)` (el
# wrapper reenvía el scope "lifespan" sin tocarlo, ver
# `SecurityHeadersMiddleware.__call__`). Ver
# `tests/test_security_headers.py::test_headers_appear_on_a_real_500_when_middleware_wraps_the_app_from_outside`.
app = create_app()
app = SecurityHeadersMiddleware(
    app,
    include_hsts=settings.environment.strip().lower() not in _NON_TLS_ENVIRONMENTS,
)
