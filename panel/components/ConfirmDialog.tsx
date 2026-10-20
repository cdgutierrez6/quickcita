"use client";

import { useEffect, useRef } from "react";

import { Button } from "./Button";
import { ErrorBanner } from "./ErrorBanner";

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  loading?: boolean;
  /** Error de la última confirmación fallida (ej. un 409 al intentar
   * desactivar). Se renderiza DENTRO del modal — el foco del usuario está
   * aquí mientras el diálogo está abierto, así que un error mostrado
   * detrás del overlay (en la página) nunca llega a verse. `null`/`undefined`
   * = sin error, no se muestra nada. */
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}

/**
 * Modal de confirmación accesible para acciones con efecto real
 * (desactivar un servicio, etc.) — nunca se ejecuta la acción sin que el
 * usuario confirme aquí primero. `role="dialog"` + `aria-modal` + cierre
 * por Escape + foco inicial en "Cancelar" (la opción segura por defecto).
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "Confirmar",
  cancelLabel = "Cancelar",
  danger = false,
  loading = false,
  error = null,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const cancelRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    cancelRef.current?.focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onCancel();
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onCancel]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4"
      onClick={(event) => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <div className="w-full max-w-sm rounded-xl bg-surface p-6 shadow-xl">
        <h2 id="confirm-dialog-title" className="text-base font-semibold text-text">
          {title}
        </h2>
        <p className="mt-2 text-sm text-text-muted">{description}</p>
        {error && (
          <div className="mt-4">
            <ErrorBanner message={error} />
          </div>
        )}
        <div className="mt-6 flex justify-end gap-3">
          <Button ref={cancelRef} type="button" variant="secondary" onClick={onCancel}>
            {cancelLabel}
          </Button>
          <Button
            type="button"
            variant={danger ? "danger" : "primary"}
            loading={loading}
            onClick={onConfirm}
          >
            {confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
