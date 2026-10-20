import type { Metadata } from "next";
import Link from "next/link";

import { EmptyState } from "@/components/EmptyState";
import { ErrorBanner } from "@/components/ErrorBanner";
import { STATUS_BADGE_CLASSES, STATUS_LABELS } from "@/lib/appointment-status";
import { formatDateTime } from "@/lib/datetime";
import { describeError } from "@/lib/error-messages";
import { serverFetch } from "@/lib/server-api";
import type {
  AppointmentListResponse,
  AppointmentStatus,
  ServiceResponse,
  StaffResponse,
} from "@/lib/types";

import { AppointmentsFilters } from "./AppointmentsFilters";

export const metadata: Metadata = { title: "Citas — QuickCita" };

interface AppointmentsSearchParams {
  status?: string;
  from?: string;
  to?: string;
  cursor?: string;
}

/** Convierte un ISO completo (lo que viaja en la URL) al formato que
 * acepta `<input type="datetime-local">` (sin zona, sin segundos) — solo
 * para rellenar el filtro al volver a esta página, no se manda así al
 * backend (eso lo hace `datetimeLocalToIso` en el submit del filtro). */
function isoToDatetimeLocal(iso: string | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export default async function AppointmentsPage({
  searchParams,
}: {
  searchParams: Promise<AppointmentsSearchParams>;
}) {
  const params = await searchParams;
  const status = params.status as AppointmentStatus | undefined;

  const query = new URLSearchParams();
  if (status) query.set("status", status);
  if (params.from) query.set("from", params.from);
  if (params.to) query.set("to", params.to);
  if (params.cursor) query.set("cursor", params.cursor);

  let page: AppointmentListResponse | null = null;
  let staffById = new Map<string, StaffResponse>();
  let serviceById = new Map<string, ServiceResponse>();
  let loadError: string | null = null;

  try {
    // En paralelo: la lista de citas y los catálogos de staff/servicios
    // que usamos solo para mostrar nombres en vez de UUIDs crudos
    // (`AppointmentResponse` solo trae `staff_id`/`service_id`, ver
    // interfaces/http/admin/schemas.py — el panel NO inventa un campo
    // nuevo del backend, resuelve el nombre del lado del cliente con
    // datos que ya tiene disponibles de otros endpoints reales).
    const [appointments, staff, services] = await Promise.all([
      serverFetch<AppointmentListResponse>(`/api/v1/appointments?${query.toString()}`),
      serverFetch<StaffResponse[]>("/api/v1/staff"),
      serverFetch<ServiceResponse[]>("/api/v1/services?include_inactive=true"),
    ]);
    page = appointments;
    staffById = new Map(staff.map((s) => [s.id, s]));
    serviceById = new Map(services.map((s) => [s.id, s]));
  } catch (err) {
    loadError = describeError(err);
  }

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-lg font-semibold text-text">Citas</h1>

      <AppointmentsFilters
        status={status ?? ""}
        from={isoToDatetimeLocal(params.from)}
        to={isoToDatetimeLocal(params.to)}
      />

      {loadError && <ErrorBanner message={loadError} />}

      {!loadError && page && page.items.length === 0 && (
        <EmptyState
          title="No hay citas con estos filtros"
          description="Prueba a limpiar los filtros o a ampliar el rango de fechas."
        />
      )}

      {!loadError && page && page.items.length > 0 && (
        <>
          <div className="overflow-x-auto rounded-xl border border-border bg-surface">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead className="border-b border-border bg-slate-50 text-text-muted">
                <tr>
                  <th scope="col" className="px-4 py-3 font-medium">Inicio</th>
                  <th scope="col" className="px-4 py-3 font-medium">Fin</th>
                  <th scope="col" className="px-4 py-3 font-medium">Profesional</th>
                  <th scope="col" className="px-4 py-3 font-medium">Servicio</th>
                  <th scope="col" className="px-4 py-3 font-medium">Estado</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {page.items.map((appointment) => (
                  <tr key={appointment.id}>
                    <td className="px-4 py-3 text-text">{formatDateTime(appointment.starts_at)}</td>
                    <td className="px-4 py-3 text-text-muted">{formatDateTime(appointment.ends_at)}</td>
                    <td className="px-4 py-3 text-text-muted">
                      {staffById.get(appointment.staff_id)?.full_name ?? "—"}
                    </td>
                    <td className="px-4 py-3 text-text-muted">
                      {serviceById.get(appointment.service_id)?.name ?? "—"}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-medium ${STATUS_BADGE_CLASSES[appointment.status]}`}
                      >
                        {STATUS_LABELS[appointment.status]}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between">
            {params.cursor ? (
              <Link
                href={`/appointments?${new URLSearchParams({ ...(status ? { status } : {}), ...(params.from ? { from: params.from } : {}), ...(params.to ? { to: params.to } : {}) }).toString()}`}
                className="text-sm font-medium text-primary hover:text-primary-hover"
              >
                Volver al inicio
              </Link>
            ) : (
              <span />
            )}

            {page.next_cursor && (
              <Link
                href={`/appointments?${new URLSearchParams({ ...(status ? { status } : {}), ...(params.from ? { from: params.from } : {}), ...(params.to ? { to: params.to } : {}), cursor: page.next_cursor }).toString()}`}
                className="text-sm font-medium text-primary hover:text-primary-hover"
              >
                Siguiente →
              </Link>
            )}
          </div>
        </>
      )}
    </div>
  );
}
