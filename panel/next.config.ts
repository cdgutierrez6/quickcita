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

/**
 * Hardening: mismos headers de seguridad que el backend
 * (`middleware/security_headers.py`, raíz del repo) — X-Content-Type-Options,
 * X-Frame-Options, Referrer-Policy — más una Content-Security-Policy propia
 * del panel (el backend no sirve HTML, así que no necesita CSP; este sí).
 *
 * `frame-ancestors 'none'` + `X-Frame-Options: DENY`: el panel admin nunca
 * debe poder incrustarse en un `<iframe>` de otro origen (clickjacking) — ni
 * siquiera del propio dominio, no hay ningún caso de uso legítimo para eso
 * en este producto.
 *
 * `'unsafe-inline'` en `script-src`/`style-src`: Next.js 15 (App Router, sin
 * middleware de nonce por request) inyecta scripts inline (`__NEXT_DATA__`,
 * bootstrap de hidratación) y Tailwind/Next inyectan algunos estilos
 * inline — sin esto, `next build` sigue compilando bien (CSP es un header
 * HTTP, no afecta el bundling), pero la app renderizada en el navegador
 * rompería en runtime (scripts/estilos bloqueados). Documentado como
 * decisión consciente, no un descuido: un CSP con nonce por request
 * requeriría `middleware.ts` + `generateNonce`, fuera del alcance de esta
 * tarea de hardening ya acotada a 4 items.
 *
 * `'unsafe-eval'` SOLO en desarrollo (`isDev`, ver abajo) — hallazgo real
 * del smoke E2E (`scripts/run_e2e.py`), no una suposición: el runtime de
 * React Refresh/HMR de `next dev` (webpack eval devtool) literalmente
 * ejecuta `eval(...)` para aplicar cada actualización de módulo, y sin
 * `'unsafe-eval'` el navegador lo bloquea con
 * `EvalError: Evaluating a string as JavaScript violates the... CSP` —
 * React nunca llega a hidratar, y el `<form>` de login cae al submit
 * nativo del navegador (GET con el password en la URL, confirmado en
 * consola real durante esta sesión). `next build`/`next start`
 * (producción) NO usan eval para ejecutar el bundle, así que
 * `'unsafe-eval'` se omite ahí — producción queda con el CSP estricto
 * original.
 *
 * `connect-src 'self'`: el navegador solo habla con el propio origen del
 * panel (ver `apiFetch` en `lib/client-api.ts` — rutas relativas, nunca al
 * backend directo); el rewrite de abajo hace de proxy server-side, así que
 * el navegador nunca necesita permiso para conectar a otro host.
 */
const isDev = process.env.NODE_ENV === "development";

const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self' data:",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const SECURITY_HEADERS = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Content-Security-Policy", value: CONTENT_SECURITY_POLICY },
];

const nextConfig: NextConfig = {
  async headers() {
    return [
      {
        source: "/:path*",
        headers: SECURITY_HEADERS,
      },
    ];
  },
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
