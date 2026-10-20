"""Hardening: tabla password_reset_tokens para el flujo de "olvidé mi
contraseña" del panel admin.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-20

Guarda el HASH sha256 del token de reset (`token_hash`), nunca el token
crudo — igual patrón que `admin_sessions.token_hash` (migración 0002): el
token crudo solo existe en el link del email en el momento de generarlo
(ver `application/auth_service.py::request_password_reset`). `ON DELETE
CASCADE` en `admin_user_id`: si se borra un `admin_user`, sus tokens de
reset pendientes deben desaparecer con él — artefacto de autenticación,
no dato de negocio (mismo razonamiento que `admin_sessions`, no el
`RESTRICT` que usan las FKs de negocio a `business_profile`).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE password_reset_tokens (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            admin_user_id UUID NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            used_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX idx_password_reset_tokens_token_hash "
        "ON password_reset_tokens (token_hash)"
    )
    op.execute(
        "CREATE INDEX idx_password_reset_tokens_admin_user "
        "ON password_reset_tokens (admin_user_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS password_reset_tokens")
