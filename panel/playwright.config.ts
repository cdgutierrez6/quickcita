import { defineConfig, devices } from "@playwright/test";

/**
 * Smoke test E2E real (RFC-009) — ver `e2e/README.md` para cómo se
 * levanta el backend real (Postgres desechable + uvicorn) ANTES de este
 * config vía `scripts/run_e2e.py` (en la raíz del repo). Este archivo
 * solo levanta el panel (`next dev`) — nunca el backend, que es
 * responsabilidad de Python/uvicorn, no de Node.
 *
 * `BACKEND_PORT` lo pone `scripts/run_e2e.py` en el entorno antes de
 * invocar `npx playwright test` — el mismo mecanismo que usa
 * `next.config.ts::rewrites` en desarrollo normal, aquí apuntando al
 * backend efímero del smoke test en vez de al de siempre (puerto 8000).
 *
 * Puerto del panel en 3100, NO 3000: esta máquina ya tiene OTRO proyecto
 * (no relacionado con QuickCita) corriendo su propio `next dev` en el
 * 3000 — confirmado en esta sesión (servía una página de e-commerce de
 * perfumes). 3100 es el primer puerto libre verificado. Configurable por
 * si algún día también choca.
 */
const PANEL_PORT = process.env.QUICKCITA_E2E_PANEL_PORT ?? "3100";

export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  fullyParallel: false,
  retries: 0,
  reporter: "list",
  use: {
    baseURL: `http://localhost:${PANEL_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: {
    command: `npm run dev -- -p ${PANEL_PORT}`,
    url: `http://localhost:${PANEL_PORT}`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: {
      BACKEND_PORT: process.env.BACKEND_PORT ?? "8000",
    },
  },
});
