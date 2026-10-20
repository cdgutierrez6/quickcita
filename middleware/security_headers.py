"""Hardening: middleware ASGI que fija los headers de seguridad de
respuesta en TODA request (API admin, webhooks, `/health` — sin excepción,
no hay ninguna ruta de este servicio que deba quedar sin ellos).

`X-Content-Type-Options`, `X-Frame-Options` y `Referrer-Policy` van
SIEMPRE. `Strict-Transport-Security` (HSTS) es la excepción: le dice al
navegador "nunca vuelvas a intentar HTTP con este host, ni siquiera la
primera vez" — correcto en producción (detrás de Traefik con TLS real, ya
decidido en la arquitectura del VPS), pero en desarrollo local
(`http://localhost`, sin TLS) rompería el flujo por completo (el
navegador se negaría a reintentar por HTTP). Por eso `include_hsts` se
decide en `app/main.py` a partir de `settings.environment`, nunca
hardcodeado aquí.

Implementado como middleware ASGI puro (envolviendo `send`), no como
`starlette.middleware.base.BaseHTTPMiddleware`: para algo tan simple como
anexar 3-4 headers a `http.response.start`, `BaseHTTPMiddleware` paga un
costo real (buffering/streaming intermedio, problemas conocidos con
background tasks) que esta tarea no necesita — mismo principio de "no
pagar infraestructura que el proyecto no pidió" que el resto del repo.
"""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_STATIC_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
)

# 2 años + subdominios — valor estándar de hardening (el mismo que usan
# las guías OWASP/Mozilla), sin `preload` (eso es una decisión operativa
# aparte, de registrar el dominio en la lista de preload de los
# navegadores, fuera del alcance de esta tarea).
_HSTS_HEADER: tuple[bytes, bytes] = (
    b"strict-transport-security",
    b"max-age=63072000; includeSubDomains",
)


class SecurityHeadersMiddleware:
    """`include_hsts=False` en desarrollo local; `True` en cualquier otro
    entorno (ver docstring del módulo)."""

    def __init__(self, app: ASGIApp, *, include_hsts: bool) -> None:
        self._app = app
        self._include_hsts = include_hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            # websockets/lifespan — estos headers solo tienen sentido en
            # respuestas HTTP reales.
            await self._app(scope, receive, send)
            return

        async def _send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(_STATIC_HEADERS)
                if self._include_hsts:
                    headers.append(_HSTS_HEADER)
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, _send_with_security_headers)
