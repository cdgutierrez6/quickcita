"""schema inicial de QuickCita

Revision ID: 0001
Revises:
Create Date: 2026-10-15

DDL crudo vía `op.execute()` en vez de `op.create_table()`: el EXCLUDE
constraint GiST, la columna generada `time_range` y los índices parciales
(`WHERE is_active`, `WHERE status = '...'`) no son expresables de forma
mantenible con el constructor de tablas de SQLAlchemy — y esta es
exactamente la migración SQL que ya fue decidida y revisada, no una
propuesta nueva. Una statement por `op.execute()` (no todo el bloque como un
solo string) para que un fallo a mitad de camino señale con precisión qué
objeto no se creó.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.execute(
        """
        CREATE TABLE business_profile (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name TEXT NOT NULL,
            timezone TEXT NOT NULL DEFAULT 'America/Bogota',
            whatsapp_provider TEXT NOT NULL DEFAULT 'meta_cloud_api'
                CHECK (whatsapp_provider IN ('meta_cloud_api','twilio')),
            whatsapp_phone_number TEXT,
            whatsapp_access_token_enc TEXT,
            whatsapp_webhook_secret_enc TEXT,
            cal_com_api_key_enc TEXT,
            cal_com_webhook_secret_enc TEXT,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE admin_users (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            business_id UUID NOT NULL REFERENCES business_profile(id) ON DELETE RESTRICT,
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'owner' CHECK (role IN ('owner','staff_admin')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX idx_admin_users_email_lower ON admin_users (lower(email))"
    )

    op.execute(
        """
        CREATE TABLE idempotency_keys (
            key TEXT PRIMARY KEY,
            scope TEXT NOT NULL CHECK (scope IN ('wa_in','calcom_evt','booking_create')),
            response JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE staff (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            business_id UUID NOT NULL REFERENCES business_profile(id) ON DELETE RESTRICT,
            full_name TEXT NOT NULL,
            cal_com_user_id TEXT,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_staff_business_active ON staff(business_id) WHERE is_active"
    )

    op.execute(
        """
        CREATE TABLE services (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            business_id UUID NOT NULL REFERENCES business_profile(id) ON DELETE RESTRICT,
            name TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
            price_cents INTEGER NOT NULL DEFAULT 0 CHECK (price_cents >= 0),
            cal_com_event_type_id TEXT,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_services_business_active ON services(business_id) WHERE is_active"
    )

    op.execute(
        """
        CREATE TABLE staff_services (
            staff_id UUID NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
            service_id UUID NOT NULL REFERENCES services(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (staff_id, service_id)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE customers (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            business_id UUID NOT NULL REFERENCES business_profile(id) ON DELETE RESTRICT,
            whatsapp_phone TEXT NOT NULL,
            full_name TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX idx_customers_business_phone ON customers(business_id, whatsapp_phone)"
    )

    op.execute(
        """
        CREATE TABLE appointments (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            business_id UUID NOT NULL REFERENCES business_profile(id) ON DELETE RESTRICT,
            staff_id UUID NOT NULL REFERENCES staff(id) ON DELETE RESTRICT,
            customer_id UUID NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
            service_id UUID NOT NULL REFERENCES services(id) ON DELETE RESTRICT,
            starts_at TIMESTAMPTZ NOT NULL,
            ends_at TIMESTAMPTZ NOT NULL CHECK (ends_at > starts_at),
            time_range TSTZRANGE GENERATED ALWAYS AS (tstzrange(starts_at, ends_at, '[)')) STORED,
            status TEXT NOT NULL DEFAULT 'pending_provider'
                CHECK (status IN ('pending_provider','confirmed','cancelled','completed','no_show','failed')),
            cal_com_booking_uid TEXT,
            idempotency_key TEXT REFERENCES idempotency_keys(key) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            EXCLUDE USING gist (staff_id WITH =, time_range WITH &&) WHERE (status NOT IN ('cancelled','failed'))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_appointments_staff_starts ON appointments(staff_id, starts_at)"
    )
    op.execute(
        "CREATE INDEX idx_appointments_pending_provider ON appointments(created_at) "
        "WHERE status = 'pending_provider'"
    )

    op.execute(
        """
        CREATE TABLE conversation_states (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            business_id UUID NOT NULL REFERENCES business_profile(id) ON DELETE RESTRICT,
            customer_id UUID NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            current_state TEXT NOT NULL,
            context JSONB NOT NULL DEFAULT '{}'::jsonb,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (business_id, customer_id)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE reminder_log (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            appointment_id UUID NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
            business_id UUID NOT NULL REFERENCES business_profile(id) ON DELETE RESTRICT,
            scheduled_for TIMESTAMPTZ NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','sending','sent','retrying','failed_permanent','skipped_cancelled')),
            attempt_count INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 5,
            next_retry_at TIMESTAMPTZ,
            sent_at TIMESTAMPTZ,
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_reminder_log_pending ON reminder_log(scheduled_for) WHERE status = 'pending'"
    )
    op.execute(
        "CREATE INDEX idx_reminder_log_retrying ON reminder_log(next_retry_at) WHERE status = 'retrying'"
    )

    op.execute(
        """
        CREATE TABLE webhook_events_log (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            business_id UUID NOT NULL REFERENCES business_profile(id) ON DELETE RESTRICT,
            provider TEXT NOT NULL CHECK (provider IN ('whatsapp','cal_com')),
            idempotency_key TEXT REFERENCES idempotency_keys(key) ON DELETE SET NULL,
            raw_payload JSONB NOT NULL,
            signature_valid BOOLEAN NOT NULL,
            received_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    # Orden inverso de dependencias de FK. Los índices asociados a cada tabla
    # (incluido el EXCLUDE, que Postgres implementa como índice) se eliminan
    # automáticamente al hacer DROP TABLE — no hace falta DROP INDEX explícito.
    op.execute("DROP TABLE IF EXISTS webhook_events_log")
    op.execute("DROP TABLE IF EXISTS reminder_log")
    op.execute("DROP TABLE IF EXISTS conversation_states")
    op.execute("DROP TABLE IF EXISTS appointments")
    op.execute("DROP TABLE IF EXISTS customers")
    op.execute("DROP TABLE IF EXISTS staff_services")
    op.execute("DROP TABLE IF EXISTS services")
    op.execute("DROP TABLE IF EXISTS staff")
    op.execute("DROP TABLE IF EXISTS idempotency_keys")
    op.execute("DROP TABLE IF EXISTS admin_users")
    op.execute("DROP TABLE IF EXISTS business_profile")
    # btree_gist NO se elimina en el downgrade: es una extensión a nivel de
    # base de datos que otro esquema en el mismo cluster podría estar usando;
    # remover extensiones no es simétrico a crearlas en el mismo sentido que
    # las tablas de este módulo.
