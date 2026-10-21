import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ForgotPasswordForm } from "@/components/ForgotPasswordForm";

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

describe("ForgotPasswordForm", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("muestra el MISMO mensaje genérico de éxito sin importar si el email existe (202)", async () => {
    mockFetchOnce(202, null);
    const user = userEvent.setup();

    render(<ForgotPasswordForm />);
    await user.type(screen.getByLabelText("Correo"), "cualquiera@example.com");
    await user.click(screen.getByRole("button", { name: /enviar enlace/i }));

    expect(await screen.findByRole("status")).toHaveTextContent(
      "Si ese correo está registrado",
    );
    // El formulario desaparece — no debe quedar un segundo intento visible
    // encima del mensaje de éxito.
    expect(screen.queryByLabelText("Correo")).not.toBeInTheDocument();
  });

  it("muestra un error claro cuando el rate limit bloquea (429), sin fingir éxito", async () => {
    mockFetchOnce(429, { detail: "too_many_attempts" });
    const user = userEvent.setup();

    render(<ForgotPasswordForm />);
    await user.type(screen.getByLabelText("Correo"), "victima@example.com");
    await user.click(screen.getByRole("button", { name: /enviar enlace/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Demasiados intentos fallidos",
    );
    // El formulario sigue disponible para reintentar más tarde.
    expect(screen.getByLabelText("Correo")).toBeInTheDocument();
  });

  it("deshabilita el botón mientras envía", async () => {
    let resolveFetch: (() => void) | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveFetch = () => resolve({ ok: true, status: 202, json: async () => null });
          }),
      ),
    );
    const user = userEvent.setup();

    render(<ForgotPasswordForm />);
    await user.type(screen.getByLabelText("Correo"), "owner@example.com");
    await user.click(screen.getByRole("button", { name: /enviar enlace/i }));

    expect(screen.getByRole("button", { name: /enviando/i })).toBeDisabled();
    resolveFetch?.();
  });

  it("incluye un link de vuelta a /login", () => {
    render(<ForgotPasswordForm />);
    expect(screen.getByRole("link", { name: /volver a iniciar sesión/i })).toHaveAttribute(
      "href",
      "/login",
    );
  });
});
