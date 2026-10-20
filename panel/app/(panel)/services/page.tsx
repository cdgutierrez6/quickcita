import type { Metadata } from "next";

import { describeError } from "@/lib/error-messages";
import { serverFetch } from "@/lib/server-api";
import type { ServiceResponse } from "@/lib/types";

import { ServicesClient } from "./ServicesClient";

export const metadata: Metadata = { title: "Servicios — QuickCita" };

/** Server Component: hace la lectura inicial (listas de solo-lectura, ver
 * frontend-senior). El toggle "ver inactivos" navega a `?include_inactive=`
 * y ESTA página vuelve a correr en el servidor con el filtro nuevo —
 * `key` en `<ServicesClient>` fuerza a React a remontarlo con los datos
 * frescos en vez de quedarse con el estado local viejo. */
export default async function ServicesPage({
  searchParams,
}: {
  searchParams: Promise<{ include_inactive?: string }>;
}) {
  const { include_inactive } = await searchParams;
  const includeInactive = include_inactive === "true";

  let services: ServiceResponse[] = [];
  let loadError: string | null = null;
  try {
    services = await serverFetch<ServiceResponse[]>(
      `/api/v1/services?include_inactive=${includeInactive}`,
    );
  } catch (err) {
    loadError = describeError(err);
  }

  return (
    <ServicesClient
      key={includeInactive ? "with-inactive" : "active-only"}
      initialServices={services}
      includeInactive={includeInactive}
      loadError={loadError}
    />
  );
}
