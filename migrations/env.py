"""Entorno de Alembic con motor ASYNC (asyncpg) — sin añadir psycopg2 como
dependencia solo para migraciones (ver pyproject.toml: la lista de deps ya
está cerrada). Patrón estándar de SQLAlchemy ("Using Asyncio with Alembic").
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# Metadata de los modelos reales — permite `alembic revision --autogenerate`
# en el futuro, aunque la revisión 0001 se escribió a mano con op.execute().
from infrastructure.db.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    configured = config.get_main_option("sqlalchemy.url")
    if not configured:
        raise RuntimeError(
            "DATABASE_URL no está seteada y alembic.ini no trae sqlalchemy.url. "
            "No se puede conectar a Postgres sin una de las dos."
        )
    return configured


def run_migrations_offline() -> None:
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
