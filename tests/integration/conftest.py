"""Fixture de sesión: cluster Postgres DESECHABLE real (`initdb` + `pg_ctl`),
migrado con `alembic upgrade head` contra el schema real del proyecto.

Por qué un cluster propio en vez de Docker: en esta máquina Docker Desktop
está en crash-loop preexistente (ver README → "Limitaciones conocidas de
este entorno"). `initdb`/`pg_ctl` sobre los binarios nativos de PostgreSQL 17
no necesitan Docker ni un servicio ya corriendo de antemano — es justo el
patrón que la REGLA #9 del usuario exige para probar un invariante frágil de
verdad (setup/teardown real, no mock), en vez de "verificarlo a mano una vez
con un cluster desechable" como se hizo originalmente.

Rama CI (GitHub Actions, ver `.github/workflows/ci.yml`): el runner ya trae
un `services: postgres:` corriendo y ya migrado (`alembic upgrade head` es
un paso previo del workflow, no de este fixture). Ahí NO tiene sentido
levantar un segundo cluster con `initdb`/`pg_ctl` — ese paso existe solo
porque esta máquina Windows no tiene un Postgres-servicio ya arriba. Por eso,
si `QUICKCITA_TEST_DATABASE_URL` está seteada (la pone el workflow de CI, no
el desarrollador), este fixture se limita a conectarse a esa URL: cero
initdb/pg_ctl, cero gestión de ciclo de vida del servidor (la gestiona el
runner). Si la variable NO está seteada —el caso de esta máquina y el de
cualquier desarrollador local— el comportamiento es exactamente el de
siempre: initdb + pg_ctl locales, sin ningún cambio de fondo.

Driver de conexión usado en ESTE fixture/tests: `asyncpg` — el driver REAL de
producción del proyecto (el mismo que usa `migrations/env.py` vía
`DATABASE_URL`). La tarea que originó este archivo partía de la premisa de
que `asyncpg` está bloqueado en esta máquina por una política de Application
Control de Windows (`DLL load failed`), y pedía usar `psycopg3` síncrono como
workaround. Esa premisa se probó explícitamente ANTES de escribir este
archivo (ver sección "Limitaciones conocidas" del README): en esta sesión,
`import asyncpg`, una conexión real contra un Postgres recién creado, y
`alembic upgrade head` con el motor async de `migrations/env.py`
funcionaron SIN NINGÚN bloqueo. Por eso este fixture usa `asyncpg`
directamente — es el driver real del proyecto, cero dependencias nuevas, y
evita mantener dos caminos de acceso a datos. `psycopg[binary]` también se
probó en esa misma sesión y funciona (ver README) como alternativa validada
si en otra sesión SÍ reaparece el bloqueo — el patrón de `initdb`/`pg_ctl` no
cambiaría, solo el cliente SQL de este `conftest.py`.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import pytest_asyncio

REPO_ROOT = Path(__file__).resolve().parents[2]

# Ruta por defecto en esta máquina Windows (ver README). Override con
# QUICKCITA_TEST_PG_BIN_DIR si tu instalación vive en otro lado, o déjalo sin
# setear si initdb/pg_ctl ya están en el PATH (típico en runners Linux de
# GitHub Actions con postgresql-server preinstalado).
_DEFAULT_WINDOWS_PG_BIN_DIR = r"C:\Program Files\PostgreSQL\17\bin"


def _tool_exe(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def _locate_pg_tool(name: str) -> str | None:
    """Devuelve el comando/ruta usable para `name` (initdb/pg_ctl/createdb),
    o None si no se encuentra en ningún lado conocido. Orden de búsqueda:
    1) QUICKCITA_TEST_PG_BIN_DIR (override explícito)
    2) PATH (shutil.which)
    3) la ruta default de PostgreSQL en Windows
    """
    override_dir = os.environ.get("QUICKCITA_TEST_PG_BIN_DIR")
    if override_dir:
        candidate = Path(override_dir, _tool_exe(name))
        return str(candidate) if candidate.exists() else None

    found_on_path = shutil.which(name)
    if found_on_path:
        return found_on_path

    if sys.platform == "win32":
        candidate = Path(_DEFAULT_WINDOWS_PG_BIN_DIR, _tool_exe(name))
        if candidate.exists():
            return str(candidate)

    return None


def _free_tcp_port() -> int:
    """Puerto efímero libre en loopback. Hay una ventana de carrera teórica
    entre liberar el socket y que `pg_ctl` lo tome — aceptable para un
    cluster de test de un solo uso; si algún día se vuelve flaky, la
    alternativa es reintentar con otro puerto."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _run(cmd: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Para comandos de un solo uso que NO dejan procesos vivos detrás
    (initdb, createdb, pg_ctl stop): seguro capturar stdout/stderr con PIPE,
    `communicate()` ve EOF en cuanto el proceso termina."""
    return subprocess.run([cmd, *args], capture_output=True, text=True)


def _run_detaching(cmd: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Para `pg_ctl start`: a diferencia de `_run`, NO usa `capture_output`
    (PIPE). `pg_ctl start` deja vivo un `postgres.exe` que en Windows hereda
    los handles de stdout/stderr del padre salvo que se indique lo
    contrario — si esos handles son el extremo de escritura de un PIPE que
    `subprocess.run` está leyendo con `communicate()`, esa lectura NUNCA ve
    EOF (el servidor sigue corriendo toda la sesión) y el `subprocess.run`
    de `pg_ctl` se queda colgado para siempre, aunque `pg_ctl` en sí ya
    haya terminado. Pasó de verdad en esta sesión (ver README →
    "Limitaciones conocidas de este entorno") y costó un proceso pytest
    colgado hasta matarlo a mano. Descartamos stdout/stderr con DEVNULL: el
    log real del servidor ya se captura por separado vía `-l server.log`.
    """
    return subprocess.run(
        [cmd, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True
    )


@dataclass(frozen=True)
class DisposablePostgres:
    port: int
    dsn_asyncpg: str  # para DATABASE_URL (SQLAlchemy async / alembic)
    dsn_asyncpg_native: str  # para asyncpg.connect() directo (sin SQLAlchemy)


def _asyncpg_native_dsn(sqlalchemy_asyncpg_dsn: str) -> str:
    """`postgresql+asyncpg://...` (lo que esperan SQLAlchemy/alembic) ->
    `postgresql://...` (el único esquema que acepta `asyncpg.connect()`
    directo — asyncpg no reconoce el sufijo `+asyncpg` de SQLAlchemy, que es
    una convención de SQLAlchemy, no de libpq)."""
    prefix = "postgresql+asyncpg://"
    if sqlalchemy_asyncpg_dsn.startswith(prefix):
        return "postgresql://" + sqlalchemy_asyncpg_dsn[len(prefix) :]
    return sqlalchemy_asyncpg_dsn


def _url_port(url: str, default: int = 5432) -> int:
    """Puerto de un DSN `postgresql(+asyncpg)://...`; usa `default` si el
    DSN no lo trae explícito (el de CI siempre lo trae — ver ci.yml)."""
    parsed_port = urlsplit(url).port
    return parsed_port if parsed_port is not None else default


@pytest.fixture(scope="session")
def postgres_cluster() -> Iterator[DisposablePostgres]:
    ci_database_url = os.environ.get("QUICKCITA_TEST_DATABASE_URL")
    if ci_database_url:
        # Rama CI — ver docstring del módulo. Sin initdb/pg_ctl: el servicio
        # de Postgres y su migración ya están arriba antes de que pytest
        # corra (pasos previos de `.github/workflows/ci.yml`).
        yield DisposablePostgres(
            port=_url_port(ci_database_url),
            dsn_asyncpg=ci_database_url,
            dsn_asyncpg_native=_asyncpg_native_dsn(ci_database_url),
        )
        return

    initdb = _locate_pg_tool("initdb")
    pg_ctl = _locate_pg_tool("pg_ctl")
    createdb = _locate_pg_tool("createdb")
    if not (initdb and pg_ctl and createdb):
        pytest.skip(
            "initdb/pg_ctl/createdb no encontrados (ni QUICKCITA_TEST_PG_BIN_DIR, "
            f"ni PATH, ni el default de Windows '{_DEFAULT_WINDOWS_PG_BIN_DIR}'). "
            "Instala PostgreSQL o configura QUICKCITA_TEST_PG_BIN_DIR para correr "
            "tests/integration/test_db_invariants.py."
        )

    tmp_root = Path(tempfile.mkdtemp(prefix="quickcita_pg_test_"))
    data_dir = tmp_root / "data"
    log_file = tmp_root / "server.log"
    port = _free_tcp_port()

    init = _run(
        initdb, "-D", str(data_dir), "-U", "postgres", "-A", "trust",
        "-E", "UTF8", "--locale=C",
    )
    if init.returncode != 0:
        shutil.rmtree(tmp_root, ignore_errors=True)
        pytest.fail(
            f"initdb falló (rc={init.returncode}):\n"
            f"STDOUT:\n{init.stdout}\nSTDERR:\n{init.stderr}"
        )

    start = _run_detaching(
        pg_ctl, "-D", str(data_dir), "-l", str(log_file), "-w", "-t", "30",
        "-o", f"-p {port} -c listen_addresses=127.0.0.1", "start",
    )
    if start.returncode != 0:
        log_contents = log_file.read_text(errors="replace") if log_file.exists() else "(sin log)"
        shutil.rmtree(tmp_root, ignore_errors=True)
        pytest.fail(f"pg_ctl start falló (rc={start.returncode}). LOG:\n{log_contents}")

    try:
        create = _run(createdb, "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "quickcita_test")
        if create.returncode != 0:
            pytest.fail(f"createdb falló:\nSTDOUT:\n{create.stdout}\nSTDERR:\n{create.stderr}")

        dsn_asyncpg = f"postgresql+asyncpg://postgres@127.0.0.1:{port}/quickcita_test"
        dsn_native = f"postgresql://postgres@127.0.0.1:{port}/quickcita_test"

        env = os.environ.copy()
        env["DATABASE_URL"] = dsn_asyncpg
        migrate = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
        if migrate.returncode != 0:
            pytest.fail(
                f"alembic upgrade head falló (rc={migrate.returncode}):\n"
                f"STDOUT:\n{migrate.stdout}\nSTDERR:\n{migrate.stderr}"
            )

        yield DisposablePostgres(
            port=port, dsn_asyncpg=dsn_asyncpg, dsn_asyncpg_native=dsn_native
        )
    finally:
        _run(pg_ctl, "-D", str(data_dir), "-m", "fast", "-w", "-t", "30", "stop")
        shutil.rmtree(tmp_root, ignore_errors=True)


@pytest_asyncio.fixture
async def db_conn(postgres_cluster: DisposablePostgres) -> AsyncIterator["asyncpg.Connection"]:  # noqa: F821
    """Conexión asyncpg nueva por test (función-scoped) contra el cluster
    desechable de sesión. No se envuelve en una transacción compartida
    deliberadamente: los tests de este módulo verifican constraints que
    Postgres evalúa al COMMIT/INSERT real, y cada test usa datos propios
    (business_profile/staff/customers nuevos) para no pisarse entre sí."""
    import asyncpg

    conn = await asyncpg.connect(postgres_cluster.dsn_asyncpg_native)
    try:
        yield conn
    finally:
        await conn.close()


@pytest_asyncio.fixture
async def db_session(
    postgres_cluster: DisposablePostgres,
) -> AsyncIterator["AsyncSession"]:  # noqa: F821
    """`AsyncSession` real (ORM) nueva por test contra el mismo cluster
    desechable, usando el mismo motor async (asyncpg) que `migrations/env.py`.

    Existe por separado de `db_conn` (asyncpg crudo) a propósito: los tests
    de este módulo que insertaban vía SQL manual nunca pasaban por el Unit of
    Work de SQLAlchemy, así que no podían detectar un mapeo incorrecto en
    `infrastructure/db/models.py` (ver
    `TestAppointmentOrmInsert` en `test_db_invariants.py`) — ese es
    exactamente el hueco que REGLA #9 pide cerrar con un test, no con un
    comentario."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(postgres_cluster.dsn_asyncpg)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        try:
            yield session
        finally:
            await session.rollback()
    await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(
    postgres_cluster: DisposablePostgres,
) -> AsyncIterator["async_sessionmaker"]:  # noqa: F821
    """`async_sessionmaker` (no una sola `AsyncSession`) para los casos de
    uso de `application/` (RFC-003/004/008) que abren VARIAS sesiones
    cortas de vida propia a lo largo de un mismo flujo (ver
    `application/booking_use_case.py`: PASO 0/1/3 son 3 sesiones
    distintas) — `db_session` de arriba da una sola sesión por test, que
    no alcanza para probar ese patrón contra Postgres real.

    `poolclass=NullPool`: los tests HTTP de `interfaces/http/` (p. ej.
    `tests/integration/test_calcom_webhook.py`) usan
    `fastapi.testclient.TestClient`, que corre el ASGI app en su PROPIO
    event loop (un portal/hilo de `anyio`), distinto del loop de
    pytest-asyncio donde corre el resto del test. Con el pool por defecto
    de SQLAlchemy, una conexión `asyncpg` abierta en un loop y reusada
    desde otro revienta con `RuntimeError: ... attached to a different
    loop` — confirmado de verdad en esta sesión, no una suposición.
    `NullPool` abre una conexión nueva en cada checkout (nunca reusa una
    ya ligada a otro loop), que es exactamente lo que un motor usado desde
    más de un event loop necesita. Costo aceptable: estos tests ya pagan
    el costo de un cluster Postgres desechable completo por sesión."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(postgres_cluster.dsn_asyncpg, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def seed_business_staff_service(
    conn: "asyncpg.Connection",  # noqa: F821
    *,
    duration_minutes: int = 30,
    cal_com_event_type_id: str | None = "42",
) -> tuple["uuid.UUID", "uuid.UUID", "uuid.UUID"]:  # noqa: F821
    """Helper de seed reusable por los tests de integración de
    `application/` (booking/cancellation/reconciliation/reminder). Mismo
    propósito que `test_db_invariants.py::_seed_business_staff_service`,
    pero expuesto aquí (en vez de duplicado en cada módulo nuevo) porque
    ahora son VARIOS módulos de test los que lo necesitan — una sola
    fuente de verdad (REGLA #9), no duplicación silenciosa. El archivo
    original se deja intacto (sigue pasando, no se tocó su lógica)."""
    import uuid

    business_id = await conn.fetchval(
        "INSERT INTO business_profile (name) VALUES ($1) RETURNING id",
        f"Test Biz {uuid.uuid4()}",
    )
    staff_id = await conn.fetchval(
        "INSERT INTO staff (business_id, full_name) VALUES ($1, 'Staff de prueba') "
        "RETURNING id",
        business_id,
    )
    service_id = await conn.fetchval(
        "INSERT INTO services (business_id, name, duration_minutes, cal_com_event_type_id) "
        "VALUES ($1, 'Servicio de prueba', $2, $3) RETURNING id",
        business_id,
        duration_minutes,
        cal_com_event_type_id,
    )
    return business_id, staff_id, service_id


async def seed_customer(
    conn: "asyncpg.Connection", business_id: "uuid.UUID"  # noqa: F821
) -> "uuid.UUID":  # noqa: F821
    import uuid

    return await conn.fetchval(
        "INSERT INTO customers (business_id, whatsapp_phone) VALUES ($1, $2) RETURNING id",
        business_id,
        f"+57300{uuid.uuid4().int % 10_000_000:07d}",
    )


# --------------------------------------------------------------------- #
# RFC-009: helpers reusables por tests/integration/test_admin_*.py — un
# solo lugar para "crear un business_profile + admin_user con password
# hasheado" y "montar la app admin completa con el DB override", mismo
# motivo que seed_business_staff_service arriba (varios módulos de test lo
# necesitan, una sola fuente de verdad en vez de duplicarlo).
# --------------------------------------------------------------------- #


async def seed_business_with_admin(
    session_factory: "async_sessionmaker",  # noqa: F821
    *,
    password: str = "contraseña-super-segura-123",
    role: str = "owner",
) -> tuple["uuid.UUID", "uuid.UUID", str]:  # noqa: F821
    """Crea un `business_profile` + su `admin_user` (password hasheado con
    argon2, igual que `interfaces/http/internal/onboarding_router.py`) vía
    ORM, sin pasar por el router de login — los tests de login/logout
    necesitan la fila YA creada de antemano para poder loguearse contra
    ella. Devuelve `(business_id, admin_user_id, email)`."""
    import uuid

    from argon2 import PasswordHasher

    from infrastructure.db.models import AdminUser, BusinessProfile

    email = f"owner-{uuid.uuid4()}@example.com"
    async with session_factory() as session:
        business = BusinessProfile(name=f"Test Biz {uuid.uuid4()}")
        session.add(business)
        await session.flush()
        admin = AdminUser(
            business_id=business.id,
            email=email,
            password_hash=PasswordHasher().hash(password),
            role=role,
        )
        session.add(admin)
        await session.commit()
        return business.id, admin.id, email


def build_admin_app(session_factory: "async_sessionmaker") -> "FastAPI":  # noqa: F821
    """App FastAPI con TODOS los routers de `interfaces/http/admin/`
    montados y `get_session` sobrescrito al cluster desechable de test —
    mismo patrón que `_build_app` de
    `tests/integration/test_onboarding_router.py`, pero compartido aquí
    porque ahora son 5 módulos de test los que necesitan la misma app."""
    from fastapi import FastAPI

    from interfaces.http.admin.appointments_router import router as appointments_router
    from interfaces.http.admin.auth_router import router as auth_router
    from interfaces.http.admin.reminders_router import router as reminders_router
    from interfaces.http.admin.services_router import router as services_router
    from interfaces.http.admin.staff_router import router as staff_router
    from interfaces.http.dependencies import get_session

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(services_router)
    app.include_router(staff_router)
    app.include_router(appointments_router)
    app.include_router(reminders_router)

    async def _override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_get_session
    return app
