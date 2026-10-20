import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LoginForm } from "@/components/LoginForm";

const pushMock = vi.fn();
const refreshMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, refresh: refreshMock }),
}));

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

describe("LoginForm", () => {
  beforeEach(() => {
    pushMock.mockClear();
    refreshMock.mockClear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("muestra un mensaje de error genérico en 401, sin distinguir la causa", async () => {
    mockFetchOnce(401, { detail: "invalid_credentials" });
    const user = userEvent.setup();

    render(<LoginForm />);

    await user.type(screen.getByLabelText("Correo"), "owner@example.com");
    await user.type(screen.getByLabelText("Contraseña"), "contraseña-equivocada");
    await user.click(screen.getByRole("button", { name: /ingresar/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Correo o contraseña incorrectos.",
    );
    expect(pushMock).not.toHaveBeenCalled();
  });

  it("redirige a /services cuando el login responde 200", async () => {
    mockFetchOnce(200, { business_id: "11111111-1111-1111-1111-111111111111", business_name: "Negocio de prueba" });
    const user = userEvent.setup();

    render(<LoginForm />);

    await user.type(screen.getByLabelText("Correo"), "owner@example.com");
    await user.type(screen.getByLabelText("Contraseña"), "contraseña-correcta");
    await user.click(screen.getByRole("button", { name: /ingresar/i }));

    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/services"));
    expect(refreshMock).toHaveBeenCalled();
  });

  it("deshabilita el botón mientras envía (loading state explícito)", async () => {
    let resolveFetch: (() => void) | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveFetch = () =>
              resolve({ ok: true, status: 200, json: async () => ({ business_id: "x", business_name: "x" }) });
          }),
      ),
    );
    const user = userEvent.setup();

    render(<LoginForm />);
    await user.type(screen.getByLabelText("Correo"), "owner@example.com");
    await user.type(screen.getByLabelText("Contraseña"), "x");
    await user.click(screen.getByRole("button", { name: /ingresar/i }));

    expect(screen.getByRole("button", { name: /ingresando/i })).toBeDisabled();
    resolveFetch?.();
  });
});
