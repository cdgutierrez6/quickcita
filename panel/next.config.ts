import type { NextConfig } from "next";

/**
 * Mismo origen panel+API en dev (decision ya tomada, ver panel/README.md):
 * el navegador SOLO habla con este servidor de Next.js -- nunca
 * directamente con FastAPI. Este rewrite hace de proxy transparente
 * server-side hacia el backend real, asi la cookie de sesion
 * httpOnly+Secure+SameSite=Lax que setea FastAPI funciona en desarrollo
 * local sin necesitar HTTPS (SameSite=Lax exige mismo origen; con dos
 * puertos distintos el navegador los trata como origenes distintos).
 *
 * Puerto del backend configurable via env var -- nunca hardcodeado
 * (constraint permanente de CLAUDE.md). BACKEND_INTERNAL_URL tiene
 * prioridad si esta seteada (URL completa); si no, BACKEND_PORT solo
 * cambia el puerto de http://localhost.
 *
 * Nota de duplicacion deliberada: esta misma funcion existe tambien en
 * lib/config.ts (para los Server Components). next.config.ts lo carga
 * Next.js con su propio loader ANTES de que el resto de la app exista,
 * asi que no puede importar lib/config.ts (usa el alias "@/*" de
 * tsconfig.json, no resuelto en este contexto). Si la logica de
 * resolucion cambia, hay que tocar las dos — es la unica duplicacion
 * intencional del panel, documentada aqui para que no se intente
 * "simplificar" importando una desde la otra y rompiendo el build.
 */
function resolveBackendUrl(): string {
  if (process.env.BACKEND_INTERNAL_URL) {
    return process.env.BACKEND_INTERNAL_URL.replace(/\/+$/, "");
  }
  const port = process.env.BACKEND_PORT ?? "8000";
  return `http://localhost:${port}`;
}

const nextConfig: NextConfig = {
  async rewrites() {
    return [
      {
        source: "/api/v1/:path*",
        destination: `${resolveBackendUrl()}/api/v1/:path*`,
      },
    ];
  },
};

export default nextConfig;
