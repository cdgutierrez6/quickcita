"use client";

import { useState } from "react";

import { ErrorBanner } from "@/components/ErrorBanner";
import { Toggle } from "@/components/Toggle";
import { apiFetch } from "@/lib/client-api";
import { describeError } from "@/lib/error-messages";
import type { ReminderSettingsResponse, UpdateReminderSettingsRequest } from "@/lib/types";

type Field = "reminders_24h_enabled" | "reminders_2h_enabled";

const LABELS: Record<Field, { title: string; description: string }> = {
  reminders_24h_enabled: {
    title: "Recordatorio 24 horas antes",
    description: "Envía un recordatorio por WhatsApp un día antes de la cita.",
  },
  reminders_2h_enabled: {
    title: "Recordatorio 2 horas antes",
    description: "Envía un recordatorio por WhatsApp dos horas antes de la cita.",
  },
};

export function SettingsClient({ initialSettings }: { initialSettings: ReminderSettingsResponse }) {
  const [settings, setSettings] = useState(initialSettings);
  const [pendingField, setPendingField] = useState<Field | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleToggle(field: Field, next: boolean) {
    setError(null);
    setPendingField(field);
    const previous = settings[field];
    // Optimista: se ve el cambio al instante, se revierte si el PATCH falla.
    setSettings((current) => ({ ...current, [field]: next }));
    try {
      const updated = await apiFetch<ReminderSettingsResponse>("/reminders/settings", {
        method: "PATCH",
        body: JSON.stringify({ [field]: next } satisfies UpdateReminderSettingsRequest),
      });
      setSettings(updated);
    } catch (err) {
      setSettings((current) => ({ ...current, [field]: previous }));
      setError(describeError(err));
    } finally {
      setPendingField(null);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-lg font-semibold text-text">Configuración</h1>

      {error && <ErrorBanner message={error} />}

      <div className="divide-y divide-border rounded-xl border border-border bg-surface">
        {(Object.keys(LABELS) as Field[]).map((field) => (
          <div key={field} className="flex items-center justify-between gap-4 px-4 py-4">
            <div>
              <p className="text-sm font-medium text-text">{LABELS[field].title}</p>
              <p className="text-sm text-text-muted">{LABELS[field].description}</p>
            </div>
            <Toggle
              checked={settings[field]}
              onChange={(next) => handleToggle(field, next)}
              label={LABELS[field].title}
              disabled={pendingField !== null}
            />
          </div>
        ))}
      </div>
    </div>
  );
}
