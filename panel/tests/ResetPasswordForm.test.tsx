import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ResetPasswordForm } from "@/components/ResetPasswordForm";

const pushMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock }),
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

describe("ResetPasswordForm", () => {
  beforeEach(() => {
    pushMock.mockClear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sin token en la URL, muestra un error claro y nunca intenta un fetch", () => {
    render(<ResetPasswordForm token={null} />);

    expect(screen.getByRole("alert")).toHaveTextContent("Este enlace no es válido");
    expect(screen.queryByLabelText("Contraseña nueva")).not.toBeInTheDocument();
  });

  it("valida que las dos contraseñas coincidan ANTES de llamar al backend", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const user = userEvent.setup();

    render(<ResetPasswordForm token="token-valido-123" />);
    await user.type(screen.getByLabelText("Contraseña nueva"), "contraseña-nueva-1");
    await user.type(screen.getByLabelText("Confirma la contraseña"), "no-coincide");
    await user.click(screen.getByRole("button", { name: /restablecer contraseña/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("no coinciden");
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("valida la longitud mínima ANTES de llamar al backend", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const user = userEvent.setup();

    render(<ResetPasswordForm token="token-valido-123" />);
    await user.type(screen.getByLabelText("Contraseña nueva"), "corta");
    await user.type(screen.getByLabelText("Confirma la contraseña"), "corta");
    await user.click(screen.getByRole("button", { name: /restablecer contraseña/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("al menos 8 caracteres");
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("envía token+new_password y redirige a /login?reset=success cuando el backend responde 204", async () => {
    mockFetchOnce(204, undefined);
    const user = userEvent.setup();

    render(<ResetPasswordForm token="token-valido-123" />);
    await user.type(screen.getByLabelText("Contraseña nueva"), "contraseña-nueva-segura");
    await user.type(screen.getByLabelText("Confirma la contraseña"), "contraseña-nueva-segura");
    await user.click(screen.getByRole("button", { name: /restablecer contraseña/i }));

    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/login?reset=success"));

    const call = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls[0];
    const body = JSON.parse(call[1].body as string);
    expect(body).toEqual({ token: "token-valido-123", new_password: "contraseña-nueva-segura" });
  });

  it("muestra un error genérico cuando el token es inválido/expirado/usado (400)", async () => {
    mockFetchOnce(400, { detail: "invalid_reset_token" });
    const user = userEvent.setup();

    render(<ResetPasswordForm token="token-expirado" />);
    await user.type(screen.getByLabelText("Contraseña nueva"), "contraseña-nueva-segura");
    await user.type(screen.getByLabelText("Confirma la contraseña"), "contraseña-nueva-segura");
    await user.click(screen.getByRole("button", { name: /restablecer contraseña/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Este enlace de recuperación no es válido o ya expiró",
    );
    expect(pushMock).not.toHaveBeenCalled();
  });
});
