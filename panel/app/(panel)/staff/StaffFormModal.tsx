"use client";

import { useState } from "react";

import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Field } from "@/components/Field";
import { Modal } from "@/components/Modal";
import { apiFetch } from "@/lib/client-api";
import { describeError } from "@/lib/error-messages";
import type { CreateStaffRequest, StaffResponse, UpdateStaffRequest } from "@/lib/types";

interface StaffFormModalProps {
  open: boolean;
  staff: StaffResponse | null; // null = creando
  onClose: () => void;
  onSaved: (staff: StaffResponse) => void;
}

export function StaffFormModal({ open, staff, onClose, onSaved }: StaffFormModalProps) {
  const isEditing = staff !== null;
  const [fullName, setFullName] = useState(staff?.full_name ?? "");
  const [calComUserId, setCalComUserId] = useState(staff?.cal_com_user_id ?? "");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const resetKey = staff?.id ?? "new";

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);

    const trimmedName = fullName.trim();
    if (!trimmedName) {
      setError("El nombre es obligatorio.");
      return;
    }
    const trimmedCalComId = calComUserId.trim();

    setSubmitting(true);
    try {
      const saved = isEditing
        ? await apiFetch<StaffResponse>(`/staff/${staff!.id}`, {
            method: "PATCH",
            body: JSON.stringify({
              full_name: trimmedName,
              cal_com_user_id: trimmedCalComId === "" ? null : trimmedCalComId,
            } satisfies UpdateStaffRequest),
          })
        : await apiFetch<StaffResponse>("/staff", {
            method: "POST",
            body: JSON.stringify({
              full_name: trimmedName,
              cal_com_user_id: trimmedCalComId === "" ? null : trimmedCalComId,
            } satisfies CreateStaffRequest),
          });
      onSaved(saved);
    } catch (err) {
      setError(describeError(err));
      setSubmitting(false);
    }
  }

  return (
    <Modal open={open} title={isEditing ? "Editar profesional" : "Nuevo profesional"} onClose={onClose}>
      <form key={resetKey} onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate>
        {error && <ErrorBanner message={error} />}

        <Field
          label="Nombre completo"
          required
          value={fullName}
          onChange={(event) => setFullName(event.target.value)}
          disabled={submitting}
          maxLength={200}
        />
        <Field
          label="ID de usuario en Cal.com (opcional)"
          value={calComUserId}
          onChange={(event) => setCalComUserId(event.target.value)}
          disabled={submitting}
          maxLength={200}
          hint="Déjalo vacío si este profesional todavía no está conectado a Cal.com."
        />

        <div className="mt-2 flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose} disabled={submitting}>
            Cancelar
          </Button>
          <Button type="submit" loading={submitting}>
            {isEditing ? "Guardar cambios" : "Crear profesional"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
