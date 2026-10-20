"use client";

/** Mensaje de éxito visible — contraparte de `ErrorBanner.tsx` para
 * confirmaciones (p. ej. "enlace de recuperación enviado",
 * "contraseña actualizada"). `role="status"` (no "alert"): es una
 * confirmación, no algo que requiera la urgencia de un error, pero sigue
 * anunciándose a lectores de pantalla sin que el usuario tenga que
 * buscarlo. */
export function SuccessBanner({ message }: { message: string }) {
  return (
    <div
      role="status"
      className="rounded-lg border border-success/30 bg-success-soft px-4 py-3 text-sm text-success"
    >
      {message}
    </div>
  );
}
