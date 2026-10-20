import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SettingsClient } from "@/app/(panel)/settings/SettingsClient";
import type { ReminderSettingsResponse } from "@/lib/types";

const INITIAL: ReminderSettingsResponse = {
  reminders_24h_enabled: true,
  reminders_2h_enabled: false,
};

function mockFetchOnce(status: number, body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: status >= 200 && status < 300,
      status,
      json: async () => body,
    }),
  );
}

describe("SettingsClient — toggle de recordatorios", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("activa el recordatorio de 2h y refleja el valor que confirma el backend", async () => {
    mockFetchOnce(200, { reminders_24h_enabled: true, reminders_2h_enabled: true });
    const user = userEvent.setup();

    render(<SettingsClient initialSettings={INITIAL} />);

    const toggle2h = screen.getByRole("switch", { name: "Recordatorio 2 horas antes" });
    expect(toggle2h).toHaveAttribute("aria-checked", "false");

    await user.click(toggle2h);

    await waitFor(() => expect(toggle2h).toHaveAttribute("aria-checked", "true"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("revierte el toggle y muestra un error claro si el PATCH falla", async () => {
    mockFetchOnce(500, { detail: "db_down" });
    const user = userEvent.setup();

    render(<SettingsClient initialSettings={INITIAL} />);

    const toggle2h = screen.getByRole("switch", { name: "Recordatorio 2 horas antes" });
    await user.click(toggle2h);

    // El update optimista se revierte a "false" cuando el PATCH falla
    // (con el mock de fetch resuelto en el mismo tick, no hay una ventana
    // observable para aserción en "true" — lo importante es que NUNCA se
    // queda en el valor optimista cuando el backend rechazó el cambio).
    await waitFor(() => expect(toggle2h).toHaveAttribute("aria-checked", "false"));
    expect(await screen.findByRole("alert")).toHaveTextContent(/error inesperado/i);
  });
});
