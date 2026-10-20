"""RFC-009: dependencia compartida por TODOS los routers de
`interfaces/http/admin/`.

`require_session` resuelve el `business_id` SIEMPRE desde la cookie de
sesión — nunca del body/query/path del cliente (mismo principio ya
aplicado en todo el repo: ver p. ej.
`interfaces/http/webhooks/calcom_webhook.py`, que tampoco confía en datos
del cliente sin validar la firma primero). Cada router admin debe usar
`Depends(require_session)` para obtener el `business_id` con el que
scopea TODAS sus queries — ningún router de este paquete debe aceptar un
`business_id` como parámetro de entrada.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from application.auth_service import SESSION_COOKIE_NAME, resolve_business_id
from domain.errors import SessionNotFoundError
from interfaces.http.dependencies import get_session


async def require_session(
    request: Request, session: AsyncSession = Depends(get_session)
) -> UUID:
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    try:
        return await resolve_business_id(session, raw_token)
    except SessionNotFoundError:
        # 401 genérico — nunca se distingue "sin cookie" de "cookie
        # inválida" de "sesión expirada" (mismo principio del resto del
        # repo: el detalle real solo existe en el mensaje de la excepción,
        # que nunca llega al cliente).
        raise HTTPException(status_code=401, detail="unauthorized") from None
