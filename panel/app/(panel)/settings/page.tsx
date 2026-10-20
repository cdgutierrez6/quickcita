import type { Metadata } from "next";

import { ErrorBanner } from "@/components/ErrorBanner";
import { describeError } from "@/lib/error-messages";
import { serverFetch } from "@/lib/server-api";
import type { ReminderSettingsResponse } from "@/lib/types";

import { SettingsClient } from "./SettingsClient";

export const metadata: Metadata = { title: "Configuración — QuickCita" };

export default async function SettingsPage() {
  try {
    const settings = await serverFetch<ReminderSettingsResponse>("/api/v1/reminders/settings");
    return <SettingsClient initialSettings={settings} />;
  } catch (err) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-lg font-semibold text-text">Configuración</h1>
        <ErrorBanner message={describeError(err)} />
      </div>
    );
  }
}
