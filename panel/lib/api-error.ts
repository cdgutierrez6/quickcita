/**
 * Error tipado compartido entre `server-api.ts` y `client-api.ts` — ambos
 * envuelven cualquier respuesta no-2xx en esta clase para que las
 * páginas/componentes puedan reaccionar al `status`/`detail` exactos del
 * backend (p. ej. el 409 de "tiene citas activas") en vez de un mensaje
 * genérico siempre. `detail` es el código que manda FastAPI
 * (`HTTPException(detail=...)`), nunca el mensaje ya traducido — la
 * traducción a texto para el usuario vive en `error-messages.ts`, una
 * sola fuente de verdad por mensaje.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/** True para fallos de red (fetch nunca llegó a tener una respuesta HTTP) —
 * distinto de un ApiError, que sí tiene un `status` real del servidor. */
export function isNetworkError(error: unknown): boolean {
  return error instanceof TypeError;
}
