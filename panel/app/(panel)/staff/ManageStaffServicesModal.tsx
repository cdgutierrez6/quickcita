"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Modal } from "@/components/Modal";
import { apiFetch } from "@/lib/client-api";
import { describeError } from "@/lib/error-messages";
import type { ReplaceStaffServicesRequest, ServiceResponse, StaffResponse } from "@/lib/types";

interface ManageStaffServicesModalProps {
  open: boolean;
  staff: StaffResponse | null;
  activeServices: ServiceResponse[];
  onClose: () => void;
  onSaved: () => void;
}

/** Checkboxes de los servicios ACTIVOS del negocio (contrato ya decidido:
 * el panel no ofrece asignar un servicio inactivo a un profesional) —
 * carga la selección actual al abrir (`GET /staff/{id}/services`) y
 * reemplaza todo el conjunto al guardar (`PUT`, todo-o-nada, igual que el
 * backend). */
export function ManageStaffServicesModal({
  open,
  staff,
  activeServices,
  onClose,
  onSaved,
}: ManageStaffServicesModalProps) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !staff) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    apiFetch<ServiceResponse[]>(`/staff/${staff.id}/services`)
      .then((current) => {
        if (!cancelled) setSelected(new Set(current.map((s) => s.id)));
      })
      .catch((err) => {
        if (!cancelled) setError(describeError(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, staff]);

  function toggle(serviceId: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(serviceId)) next.delete(serviceId);
      else next.add(serviceId);
      return next;
    });
  }

  async function handleSave() {
    if (!staff) return;
    setSaving(true);
    setError(null);
    try {
      await apiFetch<ServiceResponse[]>(`/staff/${staff.id}/services`, {
        method: "PUT",
        body: JSON.stringify({ service_ids: [...selected] } satisfies ReplaceStaffServicesRequest),
      });
      onSaved();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal open={open} title={`Servicios de ${staff?.full_name ?? ""}`} onClose={onClose}>
      <div className="flex flex-col gap-4">
        {error && <ErrorBanner message={error} />}

        {loading ? (
          <p className="text-sm text-text-muted">Cargando servicios...</p>
        ) : activeServices.length === 0 ? (
          <p className="text-sm text-text-muted">
            No hay servicios activos todavía. Crea uno en la pestaña Servicios primero.
          </p>
        ) : (
          <fieldset className="flex max-h-64 flex-col gap-2 overflow-y-auto">
            <legend className="sr-only">Servicios que ofrece este profesional</legend>
            {activeServices.map((service) => (
              <label
                key={service.id}
                className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-text hover:bg-slate-50"
              >
                <input
                  type="checkbox"
                  checked={selected.has(service.id)}
                  onChange={() => toggle(service.id)}
                  disabled={saving}
                  className="h-4 w-4 cursor-pointer rounded border-border text-primary focus:ring-primary/30"
                />
                {service.name}
              </label>
            ))}
          </fieldset>
        )}

        <div className="mt-2 flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose} disabled={saving}>
            Cancelar
          </Button>
          <Button type="button" onClick={handleSave} loading={saving} disabled={loading}>
            Guardar
          </Button>
        </div>
      </div>
    </Modal>
  );
}
