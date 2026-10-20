/**
 * El backend solo conoce `price_cents` (entero, ver
 * `interfaces/http/admin/services_router.py`) — el panel lo muestra/edita
 * en unidades mayores (ej. pesos) porque pedirle al usuario que piense en
 * centavos es mala UX, no porque el contrato cambie. Estas dos funciones
 * son el único lugar donde ocurre esa conversión (una sola fuente de
 * verdad, evita que cada formulario redondee distinto).
 */

/** `price_cents` (entero) -> string para un <input type="number" step="0.01">. */
export function centsToInputValue(cents: number): string {
  return (cents / 100).toFixed(2);
}

/**
 * string de un input -> `price_cents` (entero), o `null` si el campo
 * está vacío (precio opcional, ver `CreateServiceRequest.price_cents`).
 * Devuelve `undefined` si el valor no es un número válido — el caller
 * debe tratarlo como error de validación, nunca enviarlo al backend.
 */
export function inputValueToCents(raw: string): number | null | undefined {
  const trimmed = raw.trim();
  if (trimmed === "") return null;
  const value = Number(trimmed);
  if (!Number.isFinite(value) || value < 0) return undefined;
  return Math.round(value * 100);
}

/** `price_cents` -> texto legible ("$12.345,00") para mostrar en tablas. */
export function formatCents(cents: number): string {
  return new Intl.NumberFormat("es-CO", {
    style: "currency",
    currency: "COP",
    maximumFractionDigits: 0,
  }).format(cents / 100);
}
