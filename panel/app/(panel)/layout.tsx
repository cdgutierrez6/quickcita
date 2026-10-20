import Link from "next/link";
import { redirect } from "next/navigation";

import { Nav } from "@/components/Nav";
import { ApiError } from "@/lib/api-error";
import { describeError } from "@/lib/error-messages";
import { serverFetch } from "@/lib/server-api";
import type { MeResponse } from "@/lib/types";

/**
 * Layout compartido de las 5 páginas autenticadas (`/services`, `/staff`,
 * `/appointments`, `/settings`). Llama `GET /api/v1/auth/me` en el
 * servidor en cada navegación (Server Component, `cache: "no-store"`) —
 * si el backend responde 401, redirige a `/login` ANTES de renderizar
 * nada del panel (evita el "flash" de contenido protegido que un guard
 * solo-cliente no evitaría, ver REGLA de frontend-senior sobre guards de
 * ruta a nivel declarativo).
 */
export default async function PanelLayout({ children }: { children: React.ReactNode }) {
  let me: MeResponse;
  try {
    me = await serverFetch<MeResponse>("/api/v1/auth/me");
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      redirect("/login");
    }
    // Red caída / 5xx: nunca una pantalla en blanco ni un redirect
    // silencioso a /login (eso borraría la sesión del usuario en su
    // cabeza sin razón) — se muestra el error con un link para recargar.
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <div className="max-w-sm rounded-xl border border-danger/30 bg-danger-soft p-6 text-center">
          <p className="text-sm font-medium text-danger">No se pudo cargar el panel</p>
          <p className="mt-2 text-sm text-danger/80">{describeError(err)}</p>
          <Link
            href="/"
            className="mt-4 inline-block rounded-lg bg-danger px-4 py-2 text-sm font-medium text-white"
          >
            Reintentar
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background">
      <Nav businessName={me.business_name} />
      <main className="mx-auto max-w-6xl px-4 py-6 sm:px-6">{children}</main>
    </div>
  );
}
