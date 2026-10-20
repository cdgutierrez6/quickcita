"""Orquesta un backend QuickCita REAL (Postgres desechable + schema migrado
+ un admin de prueba sembrado) para el smoke test E2E de `panel/e2e/` —
RFC-009.

Por qué existe este script en vez de reusar `tests/integration/conftest.py`
tal cual: ese archivo define *fixtures de pytest* (decoradas con
`@pytest.fixture`), pensadas para vivir dentro de un proceso pytest que
hace su propio setup/teardown por test/sesión. Un smoke test E2E con
Playwright es un proceso de un solo uso, de vida más larga que un test
individual, que necesita el cluster arriba MIENTRAS corre `next dev` +
Playwright en otro proceso — no tiene sentido forzarlo dentro de pytest.

En vez de DUPLICAR la lógica de "cluster Postgres desechable vía
initdb/pg_ctl" (que ya existe y está probada en `tests/integration/
conftest.py`), este script IMPORTA sus funciones de módulo (no son
fixtures, son funciones Python normales: `_locate_pg_tool`,
`_free_tcp_port`, `_run`, `_run_detaching`, `DisposablePostgres`,
`seed_business_with_admin`) — una sola fuente de verdad para ese patrón,
ver REGLA #9 de CLAUDE.md. Si ese patrón cambia (p. ej. otro driver SQL),
solo hay que tocarlo ahí.

Subcomandos:

    python scripts/e2e_backend.py start
        Crea el cluster, migra (`alembic upgrade head`), siembra un
        business_profile + admin_user con credenciales fijas, e imprime
        UNA línea JSON a stdout con todo lo necesario para levantar
        uvicorn y loguearse. El servidor Postgres queda corriendo en
        background (pg_ctl ya lo deja así) — este proceso termina solo,
        no se queda vivo.

    python scripts/e2e_backend.py stop --data-dir <dir>
        Para el Postgres desechable de ese `--data-dir` (lee el puerto
        del propio directorio de datos vía `pg_ctl status`) y borra el
        directorio temporal. Idempotente: no falla si ya está parado.

Ver `panel/e2e/README.md` para el script bash que encadena esto con
uvicorn + `next dev` + Playwright, y las limitaciones conocidas de esta
máquina.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

# Password FIJA del admin de prueba sembrado por este script. El email y
# el nombre del negocio NO se fijan aquí a propósito: `seed_business_with_admin`
# (tests/integration/conftest.py) genera ambos con un `uuid4()` aleatorio
# (para que tests paralelos nunca choquen) y los devuelve — este script
# los REENVÍA tal cual en el JSON de salida en vez de asumir un valor fijo
# que nunca coincidiría con lo que de verdad quedó en la fila (ver el bug
# real que esto corrigió: la primera versión de este script asumía un
# email fijo y el login fallaba con 401 porque la fila sembrada tenía
# otro distinto). Una sola fuente de verdad, igual que el resto de este
# script reusa conftest.py en vez de reimplementar su lógica.
E2E_PASSWORD = "contraseña-e2e-super-segura-123"


def _generate_master_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def _run_migrations(database_url: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"alembic upgrade head falló (rc={result.returncode}):\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


async def _seed_admin(database_url: str) -> tuple[str, str, str, str]:
    """Devuelve `(business_id, admin_user_id, email, business_name)` como
    strings. Reusa `seed_business_with_admin` de
    `tests/integration/conftest.py` — mismo hash argon2 que usa el
    onboarding real, ninguna lógica nueva. `email` viene de ESE helper
    (genera uno aleatorio); `business_name` se lee después porque
    `seed_business_with_admin` no lo devuelve."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from infrastructure.db.models import BusinessProfile
    from tests.integration.conftest import seed_business_with_admin

    engine = create_async_engine(database_url)
    try:
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        business_id, admin_user_id, email = await seed_business_with_admin(
            session_factory, password=E2E_PASSWORD
        )
        async with session_factory() as session:
            business = await session.get(BusinessProfile, business_id)
            business_name = business.name if business is not None else ""
        return str(business_id), str(admin_user_id), email, business_name
    finally:
        await engine.dispose()


def start_cluster() -> dict:
    """Función reusable (CLI `start` Y `scripts/run_e2e.py` la importan
    directo, sin pasar por subprocess+JSON) — crea el cluster desechable,
    migra, siembra el admin de prueba, y devuelve el dict que la CLI
    imprime como JSON. Lanza `RuntimeError` si algo falla (ya con el
    cluster parado y el tmpdir limpio, nunca deja un cluster colgado)."""
    from tests.integration.conftest import _free_tcp_port, _locate_pg_tool, _run, _run_detaching

    initdb = _locate_pg_tool("initdb")
    pg_ctl = _locate_pg_tool("pg_ctl")
    createdb = _locate_pg_tool("createdb")
    if not (initdb and pg_ctl and createdb):
        raise RuntimeError(
            "initdb/pg_ctl/createdb no encontrados. Mismo problema que "
            "tests/integration/conftest.py — instala PostgreSQL o configura "
            "QUICKCITA_TEST_PG_BIN_DIR."
        )

    tmp_root = Path(tempfile.mkdtemp(prefix="quickcita_e2e_pg_"))
    data_dir = tmp_root / "data"
    log_file = tmp_root / "server.log"
    port = _free_tcp_port()

    init = _run(
        str(initdb), "-D", str(data_dir), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C"
    )
    if init.returncode != 0:
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise RuntimeError(f"initdb falló: {init.stderr}")

    start = _run_detaching(
        str(pg_ctl),
        "-D",
        str(data_dir),
        "-l",
        str(log_file),
        "-w",
        "-t",
        "30",
        "-o",
        f"-p {port} -c listen_addresses=127.0.0.1",
        "start",
    )
    if start.returncode != 0:
        log_contents = log_file.read_text(errors="replace") if log_file.exists() else "(sin log)"
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise RuntimeError(f"pg_ctl start falló. LOG: {log_contents}")

    try:
        create = _run(str(createdb), "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "quickcita_test")
        if create.returncode != 0:
            raise RuntimeError(f"createdb falló: {create.stderr}")

        database_url = f"postgresql+asyncpg://postgres@127.0.0.1:{port}/quickcita_test"
        _run_migrations(database_url)
        business_id, admin_user_id, email, business_name = asyncio.run(_seed_admin(database_url))

        return {
            "database_url": database_url,
            "master_key": _generate_master_key(),
            "pg_port": port,
            "pg_data_dir": str(data_dir),
            "business_id": business_id,
            "admin_user_id": admin_user_id,
            "business_name": business_name,
            "email": email,
            "password": E2E_PASSWORD,
        }
    except Exception:
        _run(str(pg_ctl), "-D", str(data_dir), "-m", "fast", "-w", "-t", "30", "stop")
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise


def stop_cluster(data_dir: str) -> None:
    from tests.integration.conftest import _locate_pg_tool, _run

    pg_ctl = _locate_pg_tool("pg_ctl")
    data_dir_path = Path(data_dir)
    if pg_ctl and data_dir_path.exists():
        _run(str(pg_ctl), "-D", str(data_dir_path), "-m", "fast", "-w", "-t", "30", "stop")
    # El tmp_root es el padre de data_dir (ver layout de start_cluster).
    shutil.rmtree(data_dir_path.parent, ignore_errors=True)


def cmd_start(_: argparse.Namespace) -> None:
    try:
        result = start_cluster()
    except RuntimeError as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(1)
    print(json.dumps(result))


def cmd_stop(args: argparse.Namespace) -> None:
    stop_cluster(args.data_dir)
    print(json.dumps({"stopped": True}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("start")

    stop_parser = subparsers.add_parser("stop")
    stop_parser.add_argument("--data-dir", required=True)

    args = parser.parse_args()
    if args.command == "start":
        cmd_start(args)
    elif args.command == "stop":
        cmd_stop(args)


if __name__ == "__main__":
    main()
