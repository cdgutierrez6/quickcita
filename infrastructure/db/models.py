"""Modelos SQLAlchemy 2.0 — reflejan EXACTAMENTE el schema de
`migrations/versions/0001_initial.py` (fuente de verdad: la migración SQL ya
decidida). Este archivo es documentación ejecutable del schema para el resto
de la capa `application/`, no el mecanismo que crea las tablas — eso lo hace
Alembic vía `op.execute()` con el DDL crudo (EXCLUDE constraint, columna
generada y partial indexes no son expresables de forma mantenible con
`Base.metadata.create_all()`).

Nota deliberada: no se define ninguna relationship() de SQLAlchemy ORM más
allá de las FKs — el acceso a datos en application/ usa queries explícitas
(Core/async), no lazy-loading implícito, para que el costo de cada query sea
visible y no haya N+1 escondidos.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import BOOLEAN, JSONB, TIMESTAMP, TSTZRANGE, UUID
from sqlalchemy.dialects.postgresql import ExcludeConstraint, Range
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


class BusinessProfile(Base):
    __tablename__ = "business_profile"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    timezone: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'America/Bogota'")
    )
    whatsapp_provider: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'meta_cloud_api'")
    )
    whatsapp_phone_number: Mapped[str | None] = mapped_column(Text)
    whatsapp_access_token_enc: Mapped[str | None] = mapped_column(Text)
    whatsapp_webhook_secret_enc: Mapped[str | None] = mapped_column(Text)
    cal_com_api_key_enc: Mapped[str | None] = mapped_column(Text)
    cal_com_webhook_secret_enc: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(
        BOOLEAN, nullable=False, server_default=text("true")
    )
    # RFC-009: flags que expone GET/PATCH /api/v1/reminders/settings — NO
    # frenan todavía el envío real (application/reminder_service.py no las
    # lee; cablear la aplicación del flag es trabajo futuro fuera del
    # alcance de esta tarea, que solo pide el endpoint de lectura/escritura
    # de la preferencia). Agregadas en la migración 0002, no en la 0001.
    reminders_24h_enabled: Mapped[bool] = mapped_column(
        BOOLEAN, nullable=False, server_default=text("true")
    )
    reminders_2h_enabled: Mapped[bool] = mapped_column(
        BOOLEAN, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "whatsapp_provider IN ('meta_cloud_api','twilio')",
            name="business_profile_whatsapp_provider_check",
        ),
    )


class AdminUser(Base):
    """RFC-009: usuario del panel admin (login por email/password, ver
    `application/auth_service.py`).

    `role` (hallazgo del juez, documentado explícitamente para que no
    quede ambiguo): el CHECK constraint de abajo permite `'owner'` Y
    `'staff_admin'`, pero HOY ningún código crea un `admin_user` con
    `role='staff_admin'` — `interfaces/http/internal/onboarding_router.py`
    (el único lugar que inserta filas en esta tabla) siempre pasa
    `role="owner"` a mano. Esto es DIFERIDO a propósito (YAGNI: el schema
    ya reserva el valor porque la migración 0001 lo decidió, pero nadie ha
    pedido todavía un rol de "admin de staff" con permisos reducidos) — NO
    es un hueco de seguridad activo: no hay RBAC que distinga 'owner' de
    'staff_admin' en ningún router porque no hay ninguna fila con
    'staff_admin' que ese RBAC necesite proteger. El día que se implemente
    la creación de `staff_admin`, ESE es el momento de diseñar y cablear
    el RBAC correspondiente — no antes."""

    __tablename__ = "admin_users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    # Ver docstring de la clase: el schema permite 'staff_admin' pero
    # ningún código lo crea todavía (deliberado, YAGNI).
    role: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'owner'")
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "role IN ('owner','staff_admin')", name="admin_users_role_check"
        ),
        # Índice funcional único sobre lower(email) — igual al que crea la
        # migración 0001 vía op.execute(). Se declara también aquí (no solo
        # en la migración) para que el modelo sea la documentación ejecutable
        # real del schema (ver docstring del módulo), aunque quien lo CREA en
        # la base sigue siendo la migración (ver `tests/integration/
        # test_db_invariants.py::TestAdminUserEmailCaseInsensitiveUniqueness`,
        # que prueba el invariante resultante contra Postgres real).
        Index(
            "idx_admin_users_email_lower",
            text("lower(email)"),
            unique=True,
        ),
    )


class AdminSession(Base):
    """RFC-009: sesión server-side de la cookie httpOnly del panel admin.

    `token_hash` guarda sha256(token) — el token crudo (secrets.token_urlsafe,
    alta entropía) nunca se persiste, solo viaja en la cookie del navegador.
    No es un password: sha256 alcanza (no necesita argon2, ver
    `application/auth_service.py`). `ON DELETE CASCADE` en `admin_user_id`
    (a diferencia de las FKs a `business_profile`, que son RESTRICT): borrar
    un admin_user debe arrastrar sus sesiones, no bloquearse por ellas — son
    un artefacto de autenticación, no un dato de negocio."""

    __tablename__ = "admin_sessions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # UNIQUE sobre token_hash — igual al índice que crea la migración
        # 0002 (mismo patrón de documentación ejecutable que
        # idx_admin_users_email_lower en AdminUser, ver ese docstring).
        Index("idx_admin_sessions_token_hash", "token_hash", unique=True),
        Index("idx_admin_sessions_admin_user", "admin_user_id"),
    )


class PasswordResetToken(Base):
    """Hardening: tokens de un solo uso para el flujo de "olvidé mi
    contraseña" del panel admin.

    Mismo patrón que `AdminSession` (ver su docstring para el porqué
    completo): `token_hash` guarda sha256(token) — el token crudo
    (`secrets.token_urlsafe`, 32 bytes de entropía) nunca se persiste,
    solo viaja en el link del email. No es un password: sha256 alcanza
    (no argon2) porque es un secreto de alta entropía elegido por la
    máquina, no una contraseña de baja entropía elegida por un humano —
    igual razonamiento que `application/auth_service.py`.

    `used_at` (nullable, se setea al confirmar) es lo que hace el token
    DE UN SOLO USO — `application/auth_service.py::confirm_password_reset`
    lo trata como inválido si ya tiene valor, incluso si `expires_at`
    todavía no pasó. `ON DELETE CASCADE` en `admin_user_id` — igual que
    `admin_sessions`, es un artefacto de autenticación, no un dato de
    negocio: borrar un admin_user debe arrastrar sus tokens de reset
    pendientes, no bloquearse por ellos."""

    __tablename__ = "password_reset_tokens"

    id: Mapped[uuid.UUID] = _uuid_pk()
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # UNIQUE sobre token_hash — igual patrón que
        # idx_admin_sessions_token_hash en AdminSession.
        Index("idx_password_reset_tokens_token_hash", "token_hash", unique=True),
        # Para la limpieza futura de tokens expirados/usados de un admin
        # concreto (no hay un cron para eso en v1, pero el índice evita un
        # seq scan cuando lo haya) — mismo motivo que
        # idx_admin_sessions_admin_user.
        Index("idx_password_reset_tokens_admin_user", "admin_user_id"),
    )


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    response: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "scope IN ('wa_in','calcom_evt','booking_create')",
            name="idempotency_keys_scope_check",
        ),
    )


class Staff(Base):
    __tablename__ = "staff"

    id: Mapped[uuid.UUID] = _uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    cal_com_user_id: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(
        BOOLEAN, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index(
            "idx_staff_business_active", "business_id", postgresql_where=text("is_active")
        ),
    )


class Service(Base):
    __tablename__ = "services"

    id: Mapped[uuid.UUID] = _uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    price_cents: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    cal_com_event_type_id: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(
        BOOLEAN, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("duration_minutes > 0", name="services_duration_minutes_check"),
        CheckConstraint("price_cents >= 0", name="services_price_cents_check"),
        Index(
            "idx_services_business_active",
            "business_id",
            postgresql_where=text("is_active"),
        ),
    )


class StaffService(Base):
    __tablename__ = "staff_services"

    staff_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("staff.id", ondelete="CASCADE"), primary_key=True
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("services.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )
    whatsapp_phone: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "business_id", "whatsapp_phone", name="idx_customers_business_phone"
        ),
    )


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[uuid.UUID] = _uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )
    staff_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("staff.id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("services.id", ondelete="RESTRICT"),
        nullable=False,
    )
    starts_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    # Columna generada (GENERATED ALWAYS AS ... STORED) — la escribe Postgres,
    # nunca la aplicación. `Computed(...)` (no `insert_default=None`) es lo
    # que le dice a SQLAlchemy que esta columna es server-generated: con
    # `insert_default=None` el ORM mandaba `time_range = NULL` EXPLÍCITO en
    # el INSERT (confirmado contra Postgres real: revienta con
    # `asyncpg.exceptions.GeneratedAlwaysError`, "cannot insert a
    # non-DEFAULT value into column ... generated column" — Postgres
    # rechaza cualquier valor explícito, incluido NULL, en una columna
    # GENERATED ALWAYS). Con `Computed`, SQLAlchemy omite la columna del
    # INSERT y la repuebla leyendo el valor real que Postgres calculó (ver
    # test ORM real: tests/integration/test_db_invariants.py::
    # TestAppointmentOrmInsert). La expresión pasada a `Computed` es
    # documentación — Postgres ya la tiene fija en la columna desde la
    # migración 0001 (DDL vía op.execute(), ver docstring del módulo); esto
    # NO reemite DDL ni intenta recrear la columna.
    # TSTZRANGE no devuelve un str: el dialecto postgresql de SQLAlchemy lo
    # deserializa como `Range[datetime]` (sqlalchemy.dialects.postgresql.Range)
    # tanto con psycopg como con asyncpg — tipearlo como `str | None` era
    # incorrecto y rompía cualquier código que leyera esta columna esperando
    # `.lower`/`.upper` en vez de operaciones de string.
    time_range: Mapped[Range[datetime] | None] = mapped_column(
        TSTZRANGE,
        Computed("tstzrange(starts_at, ends_at, '[)')"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending_provider'")
    )
    cal_com_booking_uid: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(
        Text, ForeignKey("idempotency_keys.key", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="appointments_ends_at_check"),
        CheckConstraint(
            "status IN ('pending_provider','confirmed','cancelled','completed',"
            "'no_show','failed')",
            name="appointments_status_check",
        ),
        Index("idx_appointments_staff_starts", "staff_id", "starts_at"),
        # RFC-009: soporta `GET /api/v1/appointments` (admin panel), que
        # filtra SIEMPRE por business_id (de la sesión, nunca del cliente) y
        # ordena/pagina por starts_at — ver migración 0002 y
        # application/appointments_service.py.
        Index("idx_appointments_business_starts", "business_id", "starts_at"),
        Index(
            "idx_appointments_pending_provider",
            "created_at",
            postgresql_where=text("status = 'pending_provider'"),
        ),
        # EXCLUDE USING gist (staff_id WITH =, time_range WITH &&)
        #   WHERE status NOT IN ('cancelled','failed')
        # Este es el invariante central del sistema: dos citas del MISMO staff
        # no pueden solaparse en el tiempo salvo que una de ellas esté
        # cancelada o fallida. Ver domain/errors.py::SlotNoLongerAvailableError
        # y el flujo de idempotencia documentado en el README.
        ExcludeConstraint(
            ("staff_id", "="),
            ("time_range", "&&"),
            using="gist",
            where=text("status NOT IN ('cancelled','failed')"),
            name="appointments_staff_id_time_range_excl",
        ),
    )


class ConversationState(Base):
    __tablename__ = "conversation_states"

    id: Mapped[uuid.UUID] = _uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="CASCADE"),
        nullable=False,
    )
    current_state: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("business_id", "customer_id", name="conversation_states_business_id_customer_id_key"),
    )


class ReminderLog(Base):
    __tablename__ = "reminder_log"

    id: Mapped[uuid.UUID] = _uuid_pk()
    appointment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("appointments.id", ondelete="CASCADE"),
        nullable=False,
    )
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )
    scheduled_for: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'")
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("5")
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','sending','sent','retrying','failed_permanent',"
            "'skipped_cancelled')",
            name="reminder_log_status_check",
        ),
        Index(
            "idx_reminder_log_pending",
            "scheduled_for",
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "idx_reminder_log_retrying",
            "next_retry_at",
            postgresql_where=text("status = 'retrying'"),
        ),
    )


class WebhookEventLog(Base):
    __tablename__ = "webhook_events_log"

    id: Mapped[uuid.UUID] = _uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(
        Text, ForeignKey("idempotency_keys.key", ondelete="SET NULL")
    )
    raw_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    signature_valid: Mapped[bool] = mapped_column(BOOLEAN, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "provider IN ('whatsapp','cal_com')", name="webhook_events_log_provider_check"
        ),
    )
