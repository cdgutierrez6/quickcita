"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBanner } from "@/components/ErrorBanner";
import type { ServiceResponse, StaffResponse } from "@/lib/types";

import { ManageStaffServicesModal } from "./ManageStaffServicesModal";
import { StaffFormModal } from "./StaffFormModal";

interface StaffClientProps {
  initialStaff: StaffResponse[];
  activeServices: ServiceResponse[];
  loadError: string | null;
}

export function StaffClient({ initialStaff, activeServices, loadError }: StaffClientProps) {
  const router = useRouter();
  const [staff, setStaff] = useState(initialStaff);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<StaffResponse | null>(null);
  const [managingServicesFor, setManagingServicesFor] = useState<StaffResponse | null>(null);

  function openCreate() {
    setEditing(null);
    setFormOpen(true);
  }

  function openEdit(person: StaffResponse) {
    setEditing(person);
    setFormOpen(true);
  }

  function handleSaved(saved: StaffResponse) {
    setStaff((current) => {
      const exists = current.some((s) => s.id === saved.id);
      return exists ? current.map((s) => (s.id === saved.id ? saved : s)) : [...current, saved];
    });
    setFormOpen(false);
    router.refresh();
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-lg font-semibold text-text">Profesionales</h1>
        <Button onClick={openCreate}>Nuevo profesional</Button>
      </div>

      {loadError && <ErrorBanner message={loadError} onRetry={() => router.refresh()} />}

      {!loadError && staff.length === 0 ? (
        <EmptyState
          title="Todavía no hay profesionales"
          description="Crea el primero para poder asignarle los servicios que ofrece."
        />
      ) : staff.length > 0 ? (
        <div className="overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full min-w-[560px] text-left text-sm">
            <thead className="border-b border-border bg-slate-50 text-text-muted">
              <tr>
                <th scope="col" className="px-4 py-3 font-medium">Nombre</th>
                <th scope="col" className="px-4 py-3 font-medium">Cal.com</th>
                <th scope="col" className="px-4 py-3 font-medium">Estado</th>
                <th scope="col" className="px-4 py-3 font-medium">
                  <span className="sr-only">Acciones</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {staff.map((person) => (
                <tr key={person.id}>
                  <td className="px-4 py-3 font-medium text-text">{person.full_name}</td>
                  <td className="px-4 py-3 text-text-muted">{person.cal_com_user_id ?? "—"}</td>
                  <td className="px-4 py-3">
                    <span
                      className={[
                        "inline-flex rounded-full px-2.5 py-0.5 text-xs font-medium",
                        person.is_active ? "bg-success-soft text-success" : "bg-slate-200 text-slate-600",
                      ].join(" ")}
                    >
                      {person.is_active ? "Activo" : "Inactivo"}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="flex justify-end gap-3">
                      <button
                        type="button"
                        onClick={() => setManagingServicesFor(person)}
                        className="cursor-pointer text-sm font-medium text-primary hover:text-primary-hover"
                      >
                        Servicios
                      </button>
                      <button
                        type="button"
                        onClick={() => openEdit(person)}
                        className="cursor-pointer text-sm font-medium text-primary hover:text-primary-hover"
                      >
                        Editar
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <StaffFormModal
        open={formOpen}
        staff={editing}
        onClose={() => setFormOpen(false)}
        onSaved={handleSaved}
      />

      <ManageStaffServicesModal
        open={managingServicesFor !== null}
        staff={managingServicesFor}
        activeServices={activeServices}
        onClose={() => setManagingServicesFor(null)}
        onSaved={() => {
          setManagingServicesFor(null);
          router.refresh();
        }}
      />
    </div>
  );
}
