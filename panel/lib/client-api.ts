"use client";

import { ApiError } from "./api-error";

/**
 * Fetch para Client Components (formularios, mutaciones, toggles). Usa
 * SIEMPRE una ruta relativa (`/api/v1/...`) — nunca una URL absoluta al
 * backend: así el navegador solo habla con el propio origen del panel
 * (mismo origen vía `next.config.ts::rewrites`), que es justo lo que hace
 * que la cookie `SameSite=Lax` del backend funcione en dev sin HTTPS (ver
 * `panel/README.md`). `credentials: "include"` reenvía esa cookie
 * httpOnly en cada request — el panel nunca la lee ni la guarda él mismo.
 */
export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, {
      ...init,
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
  } catch (err) {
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
