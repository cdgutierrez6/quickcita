"""Orquestador del smoke test E2E real de `panel/e2e/` — RFC-009.

Encadena, en el MISMO proceso Python (evita el bug real que esta sesión
encontró: lanzar `uvicorn` con `&` desde Git Bash en Windows hace que
`$!` devuelva el PID de un wrapper de MSYS, no el de `python.exe` — matar
ese PID nunca mata el proceso real, dejando un uvicorn zombie apuntando a
un Postgres ya destruido. `subprocess.Popen` desde Python sí devuelve el
PID real en Windows, así que la limpieza en el `finally` de abajo
funciona de verdad):

  1. Levanta el cluster Postgres desechable + lo migra + siembra un admin
     de prueba (`scripts/e2e_backend.py::start_cluster`).
  2. Levanta `uvicorn app.main:app` real contra ese Postgres.
  3. Corre `npx playwright test` dentro de `panel/` (que a su vez levanta
     `next dev` vía `webServer` en `playwright.config.ts`), pasándole el
     puerto del backend y las credenciales sembradas por variables de
     entorno.
  4. SIEMPRE limpia en el `finally`: mata uvicorn por su PID real, para
     el cluster Postgres y borra su directorio temporal — incluso si
     Playwright falla o este script se interrumpe con Ctrl+C.

Uso:  python scripts/run_e2e.py
Variables de entorno que entiende:
  QUICKCITA_E2E_PORT   puerto para el uvicorn de este smoke test
                       (default 8099 — DISTINTO del 8000 de desarrollo
                       normal, para poder correr ambos a la vez).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PANEL_DIR = REPO_ROOT / "panel"
sys.path.insert(0, str(REPO_ROOT))

from scripts.e2e_backend import start_cluster, stop_cluster  # noqa: E402


def _wait_for_health(port: int, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError) as exc:
            last_error = exc
        time.sleep(0.5)
    raise RuntimeError(f"El backend no respondió /health en {timeout_s}s: {last_error}")


def main() -> int:
    port = int(os.environ.get("QUICKCITA_E2E_PORT", "8099"))

    print("[run_e2e] Levantando Postgres desechable + migrando + sembrando admin...")
    cluster = start_cluster()
    print(
        f"[run_e2e] Cluster listo: puerto={cluster['pg_port']} "
        f"negocio='{cluster['business_name']}' email={cluster['email']}"
    )

    uvicorn_proc: subprocess.Popen | None = None
    exit_code = 1
    try:
        backend_env = os.environ.copy()
        backend_env["DATABASE_URL"] = cluster["database_url"]
        backend_env["QUICKCITA_MASTER_KEY"] = cluster["master_key"]

        print(f"[run_e2e] Levantando uvicorn real en el puerto {port}...")
        uvicorn_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
            cwd=str(REPO_ROOT),
            env=backend_env,
        )
        _wait_for_health(port)
        print("[run_e2e] Backend real arriba y /health responde 200.")

        playwright_env = os.environ.copy()
        playwright_env["BACKEND_PORT"] = str(port)
        playwright_env["QUICKCITA_E2E_EMAIL"] = cluster["email"]
        playwright_env["QUICKCITA_E2E_PASSWORD"] = cluster["password"]
        playwright_env["QUICKCITA_E2E_BUSINESS_NAME"] = cluster["business_name"]

        print("[run_e2e] Corriendo Playwright (levanta `next dev` solo, vía webServer)...")
        result = subprocess.run(
            ["npx", "playwright", "test"],
            cwd=str(PANEL_DIR),
            env=playwright_env,
            shell=sys.platform == "win32",
        )
        exit_code = result.returncode
    finally:
        if uvicorn_proc is not None and uvicorn_proc.poll() is None:
            print(f"[run_e2e] Deteniendo uvicorn real (PID {uvicorn_proc.pid})...")
            uvicorn_proc.terminate()
            try:
                uvicorn_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                uvicorn_proc.kill()
                uvicorn_proc.wait(timeout=10)

        print(f"[run_e2e] Deteniendo Postgres desechable ({cluster['pg_data_dir']})...")
        stop_cluster(cluster["pg_data_dir"])

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
