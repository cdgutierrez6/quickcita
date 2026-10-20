import { ApiError, isNetworkError } from "./api-error";

/**
 * Traduce el `detail` (código) que manda el backend a un mensaje legible
 * para el usuario del panel — una sola fuente de verdad, en vez de que
 * cada página reimplemente su propio switch. Nunca se expone un stack
 * trace ni el mensaje crudo de una excepción de Python.
 *
 * IMPORTANTE: `invalid_credentials` y `unauthorized` del login usan
 * deliberadamente el MISMO mensaje genérico — el backend ya decidió no
 * distinguir "el email no existe" de "la contraseña es incorrecta"
 * (ver `application/auth_service.py::authenticate`); el panel no puede
 * reintroducir esa distinción filtrándola por otro código de error.
 */
const KNOWN_MESSAGES: Record<string, string> = {
  invalid_credentials: "Correo o contraseña incorrectos.",
  unauthorized: "Tu sesión expiró o no es válida. Inicia sesión de nuevo.",
  too_many_attempts: "Demasiados intentos fallidos. Espera un momento y vuelve a intentar.",
  not_found: "No se encontró el recurso. Puede que ya no exista.",
  invalid_cursor: "No se pudo cargar esa página de resultados. Vuelve al inicio del listado.",
  invalid_status: "El filtro de estado no es válido.",
  service_has_active_appointments:
    "No se puede desactivar: este servicio todavía tiene citas pendientes o confirmadas.",
  staff_has_active_appointments:
    "No se puede desactivar: este profesional todavía tiene citas pendientes o confirmadas.",
  invalid_reset_token:
    "Este enlace de recuperación no es válido o ya expiró. Solicita uno nuevo.",
};

export function messageForApiError(error: ApiError): string {
  return KNOWN_MESSAGES[error.detail] ?? `Ocurrió un error inesperado (${error.status}). Intenta de nuevo.`;
}

/** Punto único para convertir CUALQUIER error atrapado en un fetch (red,
 * 4xx, 5xx) en un mensaje mostrable — usado por todos los componentes que
 * hacen fetch, para cumplir "todo fetch que falle muestra un mensaje
 * claro, nunca una pantalla en blanco". */
export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return messageForApiError(error);
  }
  if (isNetworkError(error)) {
    return "No se pudo conectar con el servidor. Verifica tu conexión e intenta de nuevo.";
  }
  return "Ocurrió un error inesperado. Intenta de nuevo.";
}
