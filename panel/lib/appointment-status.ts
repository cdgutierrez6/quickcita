import type { AppointmentStatus } from "./types";

/** Etiquetas en español para el `CHECK constraint` real de
 * `infrastructure/db/models.py::Appointment` (ver también
 * `interfaces/http/admin/appointments_router.py::_VALID_STATUSES`). */
export const STATUS_LABELS: Record<AppointmentStatus, string> = {
  pending_provider: "Pendiente",
  confirmed: "Confirmada",
  cancelled: "Cancelada",
  completed: "Completada",
  no_show: "No asistió",
  failed: "Fallida",
};

export const STATUS_BADGE_CLASSES: Record<AppointmentStatus, string> = {
  pending_provider: "bg-amber-100 text-amber-800",
  confirmed: "bg-emerald-100 text-emerald-800",
  cancelled: "bg-slate-200 text-slate-700",
  completed: "bg-indigo-100 text-indigo-800",
  no_show: "bg-rose-100 text-rose-800",
  failed: "bg-rose-100 text-rose-800",
};
