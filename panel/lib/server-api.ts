import "server-only";

import { cookies } from "next/headers";

import { ApiError } from "./api-error";
import { BACKEND_URL } from "./config";

/**
 * Fetch para Server Components / layouts — habla DIRECTO con el backend
 * (`BACKEND_URL`, nunca a través del rewrite de `next.config.ts`: ese
 * rewrite solo existe para que el NAVEGADOR hable con un solo origen;
 * este fetch corre dentro del propio proceso Node de Next.js, no en el
 * navegador, así que `SameSite` no aplica aquí — lo único que hace falta
 * es reenviar la cookie de sesión que llegó con el request original,
 * algo que `fetch` del servidor nunca hace solo).
 *
 * `cache: "no-store"`: todo dato de este panel es específico de la
 * sesión del negocio logueado — cachear entre requests de distintos
 * negocios sería una fuga de datos entre tenants.
 */
export async function serverFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const cookieStore = await cookies();
  const cookieHeader = cookieStore.toString();

  let res: Response;
  try {
    res = await fetch(`${BACKEND_URL}${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.headers ?? {}),
        cookie: cookieHeader,
      },
    });
  } catch (err) {
    // Fallo de red real (backend caído, DNS, etc.) — se envuelve como
    // ApiError status 0 para que el caller tenga un solo tipo de error
    // que manejar (ver describeError en error-messages.ts).
    throw new ApiError(0, err instanceof Error ? err.message : "network_error");
  }

  if (!res.ok) {
    throw new ApiError(res.status, await extractDetail(res));
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

async function extractDetail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    return typeof body.detail === "string" ? body.detail : `http_${res.status}`;
  } catch {
    return `http_${res.status}`;
  }
}
