"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/Button";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBanner } from "@/components/ErrorBanner";
import { apiFetch } from "@/lib/client-api";
import { formatCents } from "@/lib/currency";
import { describeError } from "@/lib/error-messages";
import type { ServiceResponse } from "@/lib/types";

import { ServiceFormModal } from "./ServiceFormModal";

interface ServicesClientProps {
  initialServices: ServiceResponse[];
  includeInactive: boolean;
  loadError: string | null;
}

export function ServicesClient({ initialServices, includeInactive, loadError }: ServicesClientProps) {
  const router = useRouter();
  const [services, setServices] = useState(initialServices);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<ServiceResponse | null>(null);
  const [pendingDeactivate, setPendingDeactivate] = useState<ServiceResponse | null>(null);
  const [deactivating, setDeactivating] = useState(false);
  const [rowError, setRowError] = useState<string | null>(null);

  function toggleIncludeInactive() {
    router.push(`/services?include_inactive=${!includeInactive}`);
  }

  function openCreate() {
    setEditing(null);
    setFormOpen(true);
  }

  function openEdit(service: ServiceResponse) {
    setEditing(service);
    setFormOpen(true);
  }

  function handleSaved(saved: ServiceResponse) {
    setServices((current) => {
      const exists = current.some((s) => s.id === saved.id);
      return exists ? current.map((s) => (s.id === saved.id ? saved : s)) : [...current, saved];
    });
    setFormOpen(false);
    router.refresh();
  }

  async function confirmDeactivate() {
    if (!pendingDeactivate) return;
    setDeactivating(true);
    setRowError(null);
    try {
      await apiFetch<void>(`/services/${pendingDeactivate.id}`, { method: "DELETE" });
      setServices((current) =>
        includeInactive
          ? current.map((s) => (s.id === pendingDeactivate.id ? { ...s, is_active: false } : s))
          : current.filter((s) => s.id !== pendingDeactivate.id),
      );
      setPendingDeactivate(null);
      router.refresh();
    } catch (err) {
      // El 409 ("tiene citas activas") se muestra tal cual lo traduce
      // describeError, DENTRO del ConfirmDialog (prop `error`) — el modal
      // sigue abierto tras el fallo y es ahí donde está el foco del
      // usuario; un banner en la página, detrás del overlay, no se vería.
      setRowError(describeError(err));
    } finally {
      setDeactivating(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-lg font-semibold text-text">Servicios</h1>
        <div className="flex items-center gap-4">
          <label className="flex items-center gap-2 text-sm text-text-muted">
            <input
              type="checkbox"
              checked={includeInactive}
              onChange={toggleIncludeInactive}
              className="h-4 w-4 cursor-pointer rounded border-border text-primary focus:ring-primary/30"
            />
            Ver inactivos
          </label>
          <Button onClick={openCreate}>Nuevo servicio</Button>
        </div>
      </div>

      {loadError && <ErrorBanner message={loadError} onRetry={() => router.refresh()} />}

      {!loadError && services.length === 0 ? (
        <EmptyState
          title="Todavía no hay servicios"
          description="Crea el primero para que tus profesionales puedan ofrecerlo."
        />
      ) : services.length > 0 ? (
        <div className="overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full min-w-[560px] text-left text-sm">
            <thead className="border-b border-border bg-slate-50 text-text-muted">
              <tr>
                <th scope="col" className="px-4 py-3 font-medium">Nombre</th>
                <th scope="col" className="px-4 py-3 font-medium">Duración</th>
                <th scope="col" className="px-4 py-3 font-medium">Precio</th>
                <th scope="col" className="px-4 py-3 font-medium">Estado</th>
                <th scope="col" className="px-4 py-3 font-medium">
                  <span className="sr-only">Acciones</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {services.map((service) => (
                <tr key={service.id}>
                  <td className="px-4 py-3 font-medium text-text">{service.name}</td>
                  <td className="px-4 py-3 text-text-muted">{service.duration_minutes} min</td>
                  <td className="px-4 py-3 text-text-muted">{formatCents(service.price_cents)}</td>
                  <td className="px-4 py-3">
                    <span
                      className={[
                        "inline-flex rounded-full px-2.5 py-0.5 text-xs font-medium",
                        service.is_active ? "bg-success-soft text-success" : "bg-slate-200 text-slate-600",
                      ].join(" ")}
                    >
                      {service.is_active ? "Activo" : "Inactivo"}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="flex justify-end gap-3">
                      <button
                        type="button"
                        onClick={() => openEdit(service)}
                        className="cursor-pointer text-sm font-medium text-primary hover:text-primary-hover"
                      >
                        Editar
                      </button>
                      {service.is_active && (
                        <button
                          type="button"
                          onClick={() => {
                            setRowError(null);
                            setPendingDeactivate(service);
                          }}
                          className="cursor-pointer text-sm font-medium text-danger hover:text-red-700"
                        >
                          Desactivar
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <ServiceFormModal
        open={formOpen}
        service={editing}
        onClose={() => setFormOpen(false)}
        onSaved={handleSaved}
      />

      <ConfirmDialog
        open={pendingDeactivate !== null}
        title="Desactivar servicio"
        description={`"${pendingDeactivate?.name}" dejará de estar disponible para nuevas citas. Esta acción se puede revertir editándolo de nuevo.`}
        confirmLabel="Desactivar"
        danger
        loading={deactivating}
        error={rowError}
        onConfirm={confirmDeactivate}
        onCancel={() => {
          setPendingDeactivate(null);
          setRowError(null);
        }}
      />
    </div>
  );
}
