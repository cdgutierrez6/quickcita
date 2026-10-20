# QuickCita — Panel admin (RFC-009)

Panel de administracion en Next.js 15 (App Router, TypeScript) que consume
la API admin de `interfaces/http/admin/` del backend FastAPI (mismo repo,
raiz `quickcita/`). Dos subproyectos desplegables por separado dentro de
un solo repo — decision de arquitectura ya tomada, no se crea un repo
nuevo para esto.

## Paginas

| Ruta | Que hace |
|---|---|
| `/login` | Login por email+password contra `POST /api/v1/auth/login`. |
| `/services` | CRUD de servicios + soft-delete (desactivar) con confirmacion. |
| `/staff` | CRUD de profesionales + asignacion de servicios por profesional + soft-delete (desactivar) con confirmacion — mismo patron que `/services`. |
| `/appointments` | Solo lectura, paginacion por cursor, filtros de estado/fecha. |
| `/settings` | Toggles de `reminders_24h_enabled` / `reminders_2h_enabled`. |

`/`, `/services`, `/staff`, `/appointments` y `/settings` viven bajo el
grupo de rutas `app/(panel)/`, cuyo `layout.tsx` llama
`GET /api/v1/auth/me` en el servidor en cada navegacion y redirige a
`/login` si la sesion no es valida (401). `/login` es la unica pagina
publica.

## Mismo origen panel+API en dev (decision ya tomada, no rediseñar)

El backend setea la cookie de sesion como
`httpOnly + Secure + SameSite=Lax` (ver
`interfaces/http/admin/auth_router.py`). `SameSite=Lax` exige que el
navegador vea al panel y a la API como **el mismo origen** — dos puertos
distintos en `localhost` (ej. `:3000` y `:8000`) son origenes distintos
para el navegador, así que la cookie no viajaría en los fetch del panel
hacia la API sin HTTPS/dominio compartido.

La solución, sin necesitar HTTPS en desarrollo local: `next.config.ts`
define un **rewrite** de `/api/v1/:path*` hacia
`http://localhost:${BACKEND_PORT}/api/v1/:path*` (puerto configurable vía
env var, ver `.env.example`). El navegador **solo** le habla al propio
servidor de Next.js (`fetch("/api/v1/...", { credentials: "include" })`,
ver `lib/client-api.ts`); Next.js hace de proxy server-side hacia FastAPI,
transparente para el navegador y para la cookie `SameSite=Lax`.

**El panel NUNCA debe leer ni guardar el token de sesión** — ni en
`localStorage`, ni en una variable JS, ni en un cookie no-httpOnly propio.
Todo el estado de sesión vive en la cookie httpOnly que el backend ya
gestiona; el panel solo la reenvía (`credentials: "include"` en el
navegador, o el header `Cookie` reenviado a mano en Server Components —
ver `lib/server-api.ts`).

### Por qué los Server Components hablan DIRECTO con el backend, sin pasar por el rewrite

El rewrite de `next.config.ts` resuelve las peticiones que llegan **al
servidor de Next.js desde afuera** (el navegador). Un `fetch` hecho desde
un Server Component corre **dentro del mismo proceso Node de Next.js**, no
es una petición HTTP entrante — pasar por el rewrite ahí sería un salto de
red innecesario (y un acoplamiento raro: el propio servidor pidiéndose a sí
mismo). `lib/server-api.ts` llama directo a `BACKEND_URL`
(`lib/config.ts`, mismo env var `BACKEND_PORT`/`BACKEND_INTERNAL_URL`) y
reenvía a mano el header `Cookie` que llegó con el request original —
`SameSite` es una regla que solo aplica a peticiones que salen de un
navegador, nunca a un fetch servidor-a-servidor, así que esto no reintroduce
el problema que el rewrite existe para evitar.

## Variables de entorno

Ver `.env.example`. Copiar a `.env.local`:

```bash
cp .env.example .env.local
```

- `BACKEND_PORT` (default `8000`): puerto del backend FastAPI en
  `http://localhost`.
- `BACKEND_INTERNAL_URL` (opcional, tiene prioridad sobre `BACKEND_PORT`):
  URL completa del backend, para cuando no es `http://localhost:<puerto>`
  (ej. un entorno remoto).

## Desarrollo local

```bash
# Terminal 1 — backend real (desde la raíz del repo, no desde panel/)
uvicorn app.main:app --reload --port 8000

# Terminal 2 — panel
cd panel
npm install
npm run dev
```

Abrir `http://localhost:3000` — el panel redirige a `/login` si no hay
sesión.

## Scripts

```bash
npm run dev          # servidor de desarrollo
npm run build        # build de producción
npm run start         # sirve el build de producción
npm run lint          # ESLint (config de create-next-app)
npm run type-check    # tsc --noEmit
npm test              # Vitest + React Testing Library (unit/componentes)
npm run test:watch    # Vitest en modo watch
npm run e2e           # Playwright (smoke test real contra backend+panel)
```

## Tests

- **Componentes** (`tests/*.test.tsx`, Vitest + React Testing Library +
  jsdom): formulario de login (muestra el error genérico en 401, redirige
  en 200), lista de servicios (renderiza, muestra el 409 de "tiene citas
  activas" al desactivar), lista de profesionales (renderiza, botón
  "Desactivar" solo si está activo, error del PATCH visible dentro del
  modal de confirmación), `ConfirmDialog` (el prop `error` se renderiza
  dentro del diálogo, nunca como alerta aparte), toggle de recordatorios
  (optimista + revierte en error).
- **E2E** (`e2e/*.spec.ts`, Playwright): smoke test real — backend real
  (Postgres desechable local, mismo patrón que
  `tests/integration/conftest.py` de la raíz del repo) + panel en modo
  dev, login real, confirma que llega a `/services`. Ver
  `e2e/README.md` para cómo se levanta y las limitaciones conocidas de
  esta máquina (Docker en crash-loop — no es un bloqueo para este smoke
  test, que usa `initdb`/`pg_ctl` nativos, no Docker).

## Decisiones técnicas ya tomadas (no rediseñar)

- Cookie httpOnly+Secure+SameSite=Lax — nunca JWT en localStorage.
- Server Components para listas de solo lectura (`services`, `staff`,
  `appointments`, `settings` leen con `lib/server-api.ts`); Client
  Components solo para formularios/interactividad (`lib/client-api.ts`).
- Sin Redux/Zustand — `useState` + fetch directo es suficiente para el
  tamaño de este panel (5 páginas, mutaciones simples). Se reconsideraría
  si el panel creciera a un dashboard con estado compartido entre muchas
  páginas no relacionadas por navegación.
- `appointments` es **solo lectura** — el panel no reemplaza a Cal.com.
  Paginación por cursor (keyset), no OFFSET — igual que el backend. La
  paginación es **solo hacia adelante** (el backend solo devuelve
  `next_cursor`, nunca uno "anterior"): "Volver al inicio" limpia el
  cursor en vez de implementar una página anterior real.

## Limitaciones conocidas / Oportunidades de mejora

- **CSRF**: no hay token CSRF explícito (decisión de alcance de v1 del
  backend, ver README raíz → RFC-009 → Gaps abiertos). `SameSite=Lax`
  cubre la mayoría de los casos pero no todos (ej. GET con efectos
  secundarios desde un link externo — no aplica aquí porque todas las
  mutaciones de este panel son POST/PATCH/PUT/DELETE).
- **Nombres de staff/servicio en `/appointments`** se resuelven en el
  cliente combinando 3 fetches (`appointments` + `staff` +
  `services?include_inactive=true`) porque `AppointmentResponse` solo
  trae los UUIDs — funciona bien para el volumen esperado de un negocio
  local, pero no escala a catálogos de miles de staff/servicios sin paginar
  esos dos fetches también.
- **Rate limit de login** es responsabilidad del backend (en memoria, por
  proceso — ver README raíz); el panel no lo duplica ni lo deshabilita.
- Sin tests de accesibilidad automatizados (axe/Lighthouse CI) todavía —
  se verificó a mano el checklist de `ui-ux-pro-max` (contraste, foco,
  `aria-*`, touch targets ≥44px) pero no hay un gate de CI para eso.
