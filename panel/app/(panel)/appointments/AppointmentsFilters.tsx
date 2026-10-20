"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/Button";
import { datetimeLocalToIso } from "@/lib/datetime";
import { APPOINTMENT_STATUSES, type AppointmentStatus } from "@/lib/types";
import { STATUS_LABELS } from "@/lib/appointment-status";

interface AppointmentsFiltersProps {
  status: AppointmentStatus | "";
  from: string; // valor crudo para <input type="datetime-local">, ya convertido por la página
  to: string;
}

/** Barra de filtros — SOLO construye la URL y navega; el fetch real de
 * `/api/v1/appointments` lo hace el Server Component de `page.tsx` al
 * recibir los nuevos `searchParams` (sigue siendo una lectura, no
 * necesita ser un Client Component). Cambiar cualquier filtro reinicia
 * el cursor: una página de resultados filtrados distinto no es "la
 * página siguiente" de la anterior. */
export function AppointmentsFilters({ status, from, to }: AppointmentsFiltersProps) {
  const router = useRouter();
  const [draftStatus, setDraftStatus] = useState(status);
  const [draftFrom, setDraftFrom] = useState(from);
  const [draftTo, setDraftTo] = useState(to);

  function applyFilters(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const params = new URLSearchParams();
    if (draftStatus) params.set("status", draftStatus);
    const fromIso = datetimeLocalToIso(draftFrom);
    const toIso = datetimeLocalToIso(draftTo);
    if (fromIso) params.set("from", fromIso);
    if (toIso) params.set("to", toIso);
    router.push(`/appointments?${params.toString()}`);
  }

  function clearFilters() {
    setDraftStatus("");
    setDraftFrom("");
    setDraftTo("");
    router.push("/appointments");
  }

  return (
    <form
      onSubmit={applyFilters}
      className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-surface p-4"
    >
      <div className="flex flex-col gap-1">
        <label htmlFor="status-filter" className="text-sm font-medium text-text">
          Estado
        </label>
        <select
          id="status-filter"
          value={draftStatus}
          onChange={(event) => setDraftStatus(event.target.value as AppointmentStatus | "")}
          className="rounded-lg border border-border px-3 py-2 text-sm text-text focus:border-primary focus:ring-2 focus:ring-primary/20"
        >
          <option value="">Todos</option>
          {APPOINTMENT_STATUSES.map((value) => (
            <option key={value} value={value}>
              {STATUS_LABELS[value]}
            </option>
          ))}
        </select>
      </div>

      <div className="flex flex-col gap-1">
        <label htmlFor="from-filter" className="text-sm font-medium text-text">
          Desde
        </label>
        <input
          id="from-filter"
          type="datetime-local"
          value={draftFrom}
          onChange={(event) => setDraftFrom(event.target.value)}
          className="rounded-lg border border-border px-3 py-2 text-sm text-text focus:border-primary focus:ring-2 focus:ring-primary/20"
        />
      </div>

      <div className="flex flex-col gap-1">
        <label htmlFor="to-filter" className="text-sm font-medium text-text">
          Hasta
        </label>
        <input
          id="to-filter"
          type="datetime-local"
          value={draftTo}
          onChange={(event) => setDraftTo(event.target.value)}
          className="rounded-lg border border-border px-3 py-2 text-sm text-text focus:border-primary focus:ring-2 focus:ring-primary/20"
        />
      </div>

      <div className="flex gap-2">
        <Button type="submit">Filtrar</Button>
        <Button type="button" variant="secondary" onClick={clearFilters}>
          Limpiar
        </Button>
      </div>
    </form>
  );
}
