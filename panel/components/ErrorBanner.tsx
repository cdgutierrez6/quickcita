"use client";

/** Mensaje de error visible e inequívoco — nunca una pantalla en blanco ni
 * un stack trace. `role="alert"` para que lectores de pantalla lo anuncien
 * sin que el usuario tenga que buscarlo. */
export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger"
    >
      <span>{message}</span>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="cursor-pointer font-medium underline underline-offset-2 hover:text-red-700"
        >
          Reintentar
        </button>
      )}
    </div>
  );
}
