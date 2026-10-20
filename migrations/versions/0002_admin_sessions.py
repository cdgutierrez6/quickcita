"""RFC-009: sesiones del panel admin + flags de recordatorios en business_profile

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-20

Dos cambios de schema para la API admin (`interfaces/http/admin/`) que el panel
Next.js (futuro) va a consumir:

1. `admin_sessions` — sesión server-side de la cookie httpOnly (decisión ya
   tomada: NUNCA JWT en localStorage). Guarda el HASH sha256 del token
   (`token_hash`), nunca el token crudo — el token en sí solo existe en la
   cookie del navegador y en memoria del proceso en el momento de crearlo
   (ver `application/auth_service.py::create_session`). `ON DELETE CASCADE`
   en `admin_user_id`: si algún día se borra un `admin_user`, sus sesiones
   quedan huérfanas sin sentido — a diferencia de las FKs a
   `business_profile` (RESTRICT, dato de negocio), esto es limpieza de un
   artefacto de autenticación, no una regla de negocio que deba bloquear el
   borrado.

2. `business_profile.reminders_24h_enabled` / `reminders_2h_enabled` — el
   contrato de `GET/PATCH /api/v1/reminders/settings` asumía que estas
   columnas ya existían (schema original); se verificó contra
   `infrastructure/db/models.py` y la migración 0001 y NO existen, así que
   se agregan aquí. `DEFAULT TRUE` para los negocios ya existentes: la
   ausencia de esta configuración hasta ahora significaba "manda los dos
   recordatorios" (comportamiento actual de `application/reminder_service.py`,
   que no tiene ningún flag que lo frene) — el default preserva ese
   comportamiento para cualquier fila ya creada, en vez de desactivar
   recordatorios por sorpresa al desplegar esta migración.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE admin_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            admin_user_id UUID NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX idx_admin_sessions_token_hash ON admin_sessions (token_hash)"
    )
    # Para el DELETE de logout y para expirar/limpiar sesiones de un admin
    # concreto (no hay un endpoint de "cerrar todas mis sesiones" en v1, pero
    # el índice evita un seq scan cuando lo haya).
    op.execute(
        "CREATE INDEX idx_admin_sessions_admin_user ON admin_sessions (admin_user_id)"
    )

    op.execute(
        "ALTER TABLE business_profile "
        "ADD COLUMN reminders_24h_enabled BOOLEAN NOT NULL DEFAULT TRUE"
    )
    op.execute(
        "ALTER TABLE business_profile "
        "ADD COLUMN reminders_2h_enabled BOOLEAN NOT NULL DEFAULT TRUE"
    )

    # Soporta el nuevo patrón de acceso de `GET /api/v1/appointments`
    # (listar SOLO por business_id de la sesión, con filtro opcional de rango
    # de fechas) — hasta ahora el único índice de `appointments` que ayuda a
    # un filtro por fecha es `idx_appointments_staff_starts`, que empieza por
    # `staff_id`, no por `business_id`. Puramente aditivo: no toca ningún
    # índice ni constraint existente.
    op.execute(
        "CREATE INDEX idx_appointments_business_starts ON appointments(business_id, starts_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_appointments_business_starts")
    op.execute("ALTER TABLE business_profile DROP COLUMN IF EXISTS reminders_2h_enabled")
    op.execute("ALTER TABLE business_profile DROP COLUMN IF EXISTS reminders_24h_enabled")
    op.execute("DROP TABLE IF EXISTS admin_sessions")
