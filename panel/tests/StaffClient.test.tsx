import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { StaffClient } from "@/app/(panel)/staff/StaffClient";
import type { StaffResponse } from "@/lib/types";

const pushMock = vi.fn();
const refreshMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, refresh: refreshMock }),
}));

const STAFF: StaffResponse = {
  id: "st1",
  full_name: "Ana Pérez",
  cal_com_user_id: null,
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

describe("StaffClient", () => {
  beforeEach(() => {
    pushMock.mockClear();
    refreshMock.mockClear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renderiza la lista de profesionales recibida del servidor", () => {
    render(<StaffClient initialStaff={[STAFF]} activeServices={[]} loadError={null} />);

    expect(screen.getByText("Ana Pérez")).toBeInTheDocument();
    expect(screen.getByText("Activo")).toBeInTheDocument();
  });

  it("no muestra el botón Desactivar para un profesional ya inactivo", () => {
    render(
      <StaffClient
        initialStaff={[{ ...STAFF, is_active: false }]}
        activeServices={[]}
        loadError={null}
      />,
    );

    expect(screen.getByText("Inactivo")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Desactivar" })).not.toBeInTheDocument();
  });

  it("desactiva un profesional: pide confirmación y refleja el estado que confirma el backend", async () => {
    mockFetchOnce(200, { ...STAFF, is_active: false });
    const user = userEvent.setup();

    render(<StaffClient initialStaff={[STAFF]} activeServices={[]} loadError={null} />);

    await user.click(screen.getByRole("button", { name: "Desactivar" }));

    // La acción nunca se ejecuta sin que el modal de confirmación aparezca
    // primero (mismo patrón que ServicesClient).
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/Ana Pérez/)).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Desactivar" }));

    await waitFor(() => expect(screen.getByText("Inactivo")).toBeInTheDocument());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/staff/st1",
      expect.objectContaining({
        method: "PATCH",
        body: JSON.stringify({ is_active: false }),
      }),
    );
  });

  it("si el PATCH de desactivar falla, muestra el error DENTRO del modal (no detrás) y lo deja abierto", async () => {
    mockFetchOnce(404, { detail: "not_found" });
    const user = userEvent.setup();

    render(<StaffClient initialStaff={[STAFF]} activeServices={[]} loadError={null} />);

    await user.click(screen.getByRole("button", { name: "Desactivar" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Desactivar" }));

    // El error vive dentro del diálogo (todavía abierto) — nunca en una
    // alerta aparte que quedaría oculta detrás del overlay.
    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("No se encontró el recurso. Puede que ya no exista.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // La mutación falló: el profesional sigue listado como activo.
    expect(screen.getByText("Activo")).toBeInTheDocument();
  });
});
