"use client";

import { useState } from "react";

import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Field } from "@/components/Field";
import { Modal } from "@/components/Modal";
import { apiFetch } from "@/lib/client-api";
import { centsToInputValue, inputValueToCents } from "@/lib/currency";
import { describeError } from "@/lib/error-messages";
import type { CreateServiceRequest, ServiceResponse, UpdateServiceRequest } from "@/lib/types";

interface ServiceFormModalProps {
  open: boolean;
  service: ServiceResponse | null; // null = creando, no editando
  onClose: () => void;
  onSaved: (service: ServiceResponse) => void;
}

export function ServiceFormModal({ open, service, onClose, onSaved }: ServiceFormModalProps) {
  const isEditing = service !== null;
  const [name, setName] = useState(service?.name ?? "");
  const [duration, setDuration] = useState(String(service?.duration_minutes ?? 30));
  const [price, setPrice] = useState(service ? centsToInputValue(service.price_cents) : "");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reinicia el formulario cada vez que se abre para un servicio distinto
  // (o para "crear") — evita arrastrar el estado del servicio anterior.
  const resetKey = service?.id ?? "new";

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);

    const trimmedName = name.trim();
    if (!trimmedName) {
      setError("El nombre es obligatorio.");
      return;
    }
    const durationMinutes = Number(duration);
    if (!Number.isInteger(durationMinutes) || durationMinutes <= 0) {
      setError("La duración debe ser un número entero mayor que 0.");
      return;
    }
    const priceCents = inputValueToCents(price);
    if (priceCents === undefined) {
      setError("El precio debe ser un número válido (o dejarlo vacío).");
      return;
    }

    setSubmitting(true);
    try {
      const saved = isEditing
        ? await apiFetch<ServiceResponse>(`/services/${service!.id}`, {
            method: "PATCH",
            body: JSON.stringify({
              name: trimmedName,
              duration_minutes: durationMinutes,
              price_cents: priceCents,
            } satisfies UpdateServiceRequest),
          })
        : await apiFetch<ServiceResponse>("/services", {
            method: "POST",
            body: JSON.stringify({
              name: trimmedName,
              duration_minutes: durationMinutes,
              price_cents: priceCents,
            } satisfies CreateServiceRequest),
          });
      onSaved(saved);
    } catch (err) {
      setError(describeError(err));
      setSubmitting(false);
    }
  }

  return (
    <Modal open={open} title={isEditing ? "Editar servicio" : "Nuevo servicio"} onClose={onClose}>
      <form key={resetKey} onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate>
        {error && <ErrorBanner message={error} />}

        <Field
          label="Nombre"
          required
          value={name}
          onChange={(event) => setName(event.target.value)}
          disabled={submitting}
          maxLength={200}
        />
        <Field
          label="Duración (minutos)"
          type="number"
          min={1}
          step={1}
          required
          value={duration}
          onChange={(event) => setDuration(event.target.value)}
          disabled={submitting}
        />
        <Field
          label="Precio (opcional)"
          type="number"
          min={0}
          step="0.01"
          placeholder="0.00"
          hint="Déjalo vacío si este servicio no tiene un precio fijo."
          value={price}
          onChange={(event) => setPrice(event.target.value)}
          disabled={submitting}
        />

        <div className="mt-2 flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose} disabled={submitting}>
            Cancelar
          </Button>
          <Button type="submit" loading={submitting}>
            {isEditing ? "Guardar cambios" : "Crear servicio"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
