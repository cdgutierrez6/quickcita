import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ServicesClient } from "@/app/(panel)/services/ServicesClient";
import type { ServiceResponse } from "@/lib/types";

const pushMock = vi.fn();
const refreshMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, refresh: refreshMock }),
}));

const SERVICE: ServiceResponse = {
  id: "s1",
  name: "Corte de cabello",
  duration_minutes: 30,
  price_cents: 2500000,
  cal_com_event_type_id: null,
  is_active: true,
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

describe("ServicesClient", () => {
  beforeEach(() => {
    pushMock.mockClear();
    refreshMock.mockClear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renderiza la lista de servicios recibida del servidor", () => {
    render(<ServicesClient initialServices={[SERVICE]} includeInactive={false} loadError={null} />);

    expect(screen.getByText("Corte de cabello")).toBeInTheDocument();
    expect(screen.getByText("30 min")).toBeInTheDocument();
    expect(screen.getByText("Activo")).toBeInTheDocument();
  });

  it("muestra el estado vacío cuando no hay servicios y no hubo error", () => {
    render(<ServicesClient initialServices={[]} includeInactive={false} loadError={null} />);

    expect(screen.getByText("Todavía no hay servicios")).toBeInTheDocument();
  });

  it("muestra el mensaje claro del 409 al intentar desactivar el único servicio con citas activas", async () => {
    mockFetchOnce(409, { detail: "service_has_active_appointments" });
    const user = userEvent.setup();

    render(<ServicesClient initialServices={[SERVICE]} includeInactive={false} loadError={null} />);

    await user.click(screen.getByRole("button", { name: "Desactivar" }));
    // El modal de confirmación debe aparecer antes de ejecutar nada.
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Desactivar" }));

    expect(
      await screen.findByText(
        "No se puede desactivar: este servicio todavía tiene citas pendientes o confirmadas.",
      ),
    ).toBeInTheDocument();
    // El servicio sigue listado como activo: la mutación falló y no se
    // actualizó el estado local de forma optimista/incorrecta.
    expect(screen.getByText("Activo")).toBeInTheDocument();
  });

  it("quita el servicio de la lista cuando la desactivación sí tiene éxito", async () => {
    mockFetchOnce(204, null);
    const user = userEvent.setup();

    render(<ServicesClient initialServices={[SERVICE]} includeInactive={false} loadError={null} />);

    await user.click(screen.getByRole("button", { name: "Desactivar" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Desactivar" }));

    await waitFor(() => expect(screen.queryByText("Corte de cabello")).not.toBeInTheDocument());
  });
});
