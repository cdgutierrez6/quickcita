/**
 * Origen interno del backend FastAPI, usado SOLO server-side (Server
 * Components, Route Handlers, `next.config.ts`) — nunca en código que
 * corre en el navegador. El navegador solo conoce el propio origen del
 * panel; ver `next.config.ts` (rewrite) y `panel/README.md`.
 *
 * Puerto configurable vía env var (`BACKEND_INTERNAL_URL` o, si solo
 * cambia el puerto, `BACKEND_PORT`) — nunca hardcodeado (CLAUDE.md regla
 * de constraints permanentes de código).
 */
function resolveBackendUrl(): string {
  if (process.env.BACKEND_INTERNAL_URL) {
    return process.env.BACKEND_INTERNAL_URL.replace(/\/+$/, "");
  }
  const port = process.env.BACKEND_PORT ?? "8000";
  return `http://localhost:${port}`;
}

export const BACKEND_URL = resolveBackendUrl();
