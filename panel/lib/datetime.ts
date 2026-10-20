/** Formato legible de fechas ISO del backend para las tablas del panel. */
export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat("es-CO", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

/** `datetime-local` value (sin zona) -> ISO 8601 con zona, para mandar al
 * backend como filtro `from`/`to` de `GET /api/v1/appointments`. */
export function datetimeLocalToIso(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return undefined;
  return date.toISOString();
}
