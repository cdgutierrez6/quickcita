# Smoke test E2E real (RFC-009)

Login real contra un backend real — Postgres desechable + `uvicorn` reales
(nada mockeado), más el panel en modo `next dev` real, manejados por
Playwright + un orquestador Python. Verifica que el login real lleva a
`/services` y que la lista se ve (vacía, porque el negocio sembrado no
tiene servicios todavía).

## Cómo correrlo

Desde la **raíz del repo** (no desde `panel/`), con el `.venv` del backend
ya creado (`pip install -e ".[dev]"`):

```bash
python scripts/run_e2e.py
```

Esto:

1. Levanta un cluster Postgres desechable (`initdb`/`pg_ctl` nativos,
   mismo patrón que `tests/integration/conftest.py` — NO usa Docker, ver
   "Por qué no Docker" abajo), lo migra (`alembic upgrade head`) y siembra
   un `business_profile` + `admin_user` de prueba
   (`scripts/e2e_backend.py`).
2. Levanta `uvicorn app.main:app` real en el puerto `8099` contra ese
   Postgres (puerto distinto del `8000` de desarrollo normal — para poder
   correr ambos a la vez sin chocar).
3. Corre `npx playwright test` dentro de `panel/`, que a su vez levanta
   `next dev` real en el puerto `3100` (ver nota de puerto abajo) con
   `BACKEND_PORT=8099` para que el rewrite de `next.config.ts` apunte al
   backend efímero.
4. Playwright abre un Chromium real, navega a `/login`, llena el
   formulario con las credenciales que sembró el paso 1 (nunca
   hardcodeadas — viajan por variables de entorno
   `QUICKCITA_E2E_EMAIL`/`QUICKCITA_E2E_PASSWORD`), confirma que llega a
   `/services` y que se ve el estado vacío ("Todavía no hay servicios").
   Un segundo test confirma que una contraseña incorrecta muestra el
   mensaje genérico y NO redirige.
5. Al terminar (éxito, fallo, o Ctrl+C), el `finally` de
   `scripts/run_e2e.py` SIEMPRE mata el `uvicorn` real por su PID y para
   + borra el cluster Postgres desechable.

Resultado verificado en esta sesión (dos corridas consecutivas, ver
`REGLA #4`): **2 passed** las dos veces, sin fugas de procesos ni de
directorios temporales después (confirmado con `netstat`/`tasklist`, no
solo confiando en el log).

## Nota de puerto: 3100, no 3000

Esta máquina ya tiene **otro proyecto, no relacionado con QuickCita**
corriendo su propio `next dev` en el puerto 3000 (confirmado en esta
sesión: servía una página de e-commerce de perfumes). `playwright.config.ts`
usa **3100** para el panel de este smoke test — no se tocó ni se mató el
proceso del otro proyecto. Configurable vía `QUICKCITA_E2E_PANEL_PORT` si
3100 también llegara a chocar en otra máquina.

## Por qué no Docker

Docker Desktop está en crash-loop preexistente en esta máquina (ver README
raíz → "Limitaciones conocidas de este entorno" y el docstring de
`tests/integration/conftest.py`) — **no es nuevo de esta tarea**, ya era
así antes de este smoke test. `initdb`/`pg_ctl` nativos (PostgreSQL 17 ya
instalado, binarios en `C:\Program Files\PostgreSQL\17\bin`) no necesitan
Docker ni un servicio ya corriendo de antemano, así que este smoke test
funciona igual aquí.

## Por qué un orquestador Python (`scripts/run_e2e.py`) y no un script bash

Se probó primero levantar `uvicorn` en background desde Git Bash
(`comando &`, matar con `kill $!`) — **falló de verdad en esta sesión**:
en Windows, Git Bash/MSYS antepone un proceso wrapper a cualquier
ejecutable nativo lanzado en background, así que `$!` da el PID de ESE
wrapper, no el de `python.exe`. Matar el wrapper no mata el proceso real,
dejando un `uvicorn` zombie apuntando a un Postgres ya destruido (pasó
exactamente así, con un 401/500 confuso como síntoma hasta diagnosticarlo
con `netstat`/`tasklist`). `subprocess.Popen` desde Python sí devuelve el
PID real en Windows — por eso el orquestador real es
`scripts/run_e2e.py`, no un script de shell.

## Qué NO cubre este smoke test (alcance deliberado)

- Solo cubre el flujo de login — no CRUD de servicios/staff, no
  paginación de citas, no el toggle de recordatorios. Esos ya tienen
  cobertura real en `panel/tests/*.test.tsx` (componentes, con fetch
  mockeado) y en `tests/integration/test_admin_*.py` (backend, contra
  Postgres real). Un smoke test E2E de login es la pieza que faltaba
  entre esas dos capas — confirma que el panel REAL y el backend REAL
  efectivamente se entienden (cookie, CORS/same-origin vía rewrite,
  contrato JSON exacto), algo que ningún test con mocks puede garantizar.
- No corre en CI todavía (ver `.github/workflows/ci.yml`): CI usa un
  Postgres como `services:` de GitHub Actions (Linux), no
  `initdb`/`pg_ctl` nativos de Windows — `scripts/e2e_backend.py` SÍ
  soporta esa rama (reusa `tests/integration/conftest.py`, que ya la
  tiene vía `QUICKCITA_TEST_DATABASE_URL`), pero conectar
  `scripts/run_e2e.py` a ese modo y añadirlo como job de CI quedó fuera
  del alcance de esta tarea — ver "Oportunidades de mejora" del resumen
  final.
