import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ConfirmDialog } from "@/components/ConfirmDialog";

describe("ConfirmDialog", () => {
  it("no muestra ninguna alerta cuando no hay error", () => {
    render(
      <ConfirmDialog
        open
        title="Desactivar servicio"
        description="¿Seguro?"
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
      />,
    );

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("muestra el mensaje de error DENTRO del diálogo, no en una alerta separada fuera de él", () => {
    render(
      <ConfirmDialog
        open
        title="Desactivar servicio"
        description="¿Seguro?"
        error="No se puede desactivar: este servicio todavía tiene citas pendientes o confirmadas."
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
      />,
    );

    const dialog = screen.getByRole("dialog");
    const alert = within(dialog).getByRole("alert");
    expect(alert).toHaveTextContent(
      "No se puede desactivar: este servicio todavía tiene citas pendientes o confirmadas.",
    );
  });
});
