import { expect, test } from "@playwright/test";

/**
 * Smoke test E2E real (RFC-009, tarea del panel): login real contra un
 * backend real (Postgres desechable + uvicorn, levantados por
 * `scripts/run_e2e.py` en la raíz del repo — ver `e2e/README.md`) y
 * confirma que se llega a `/services` y se ve la lista (vacía o no).
 *
 * Las credenciales las siembra `scripts/e2e_backend.py` y llegan aquí
 * por variables de entorno — nunca hardcodeadas en este archivo, para
 * que un valor fijo nunca pueda desincronizarse del admin real sembrado
 * (ver el bug real que esto evita, documentado en
 * `scripts/e2e_backend.py`).
 */
const EMAIL = process.env.QUICKCITA_E2E_EMAIL;
const PASSWORD = process.env.QUICKCITA_E2E_PASSWORD;

test.skip(
  !EMAIL || !PASSWORD,
  "QUICKCITA_E2E_EMAIL/QUICKCITA_E2E_PASSWORD no están seteadas — este spec solo corre " +
    "orquestado por scripts/run_e2e.py (o con esas env vars puestas a mano contra un backend real).",
);

test("login real lleva a /services y muestra la lista (aunque esté vacía)", async ({ page }) => {
  await page.goto("/login");

  await page.getByLabel("Correo").fill(EMAIL!);
  await page.getByLabel("Contraseña").fill(PASSWORD!);
  await page.getByRole("button", { name: "Ingresar" }).click();

  await expect(page).toHaveURL(/\/services$/);
  await expect(page.getByRole("heading", { name: "Servicios" })).toBeVisible();
  // Negocio recién sembrado, sin servicios todavía -> estado vacío
  // explícito (nunca una pantalla en blanco ni un spinner infinito).
  await expect(page.getByText("Todavía no hay servicios")).toBeVisible();

  // Nav real: el nombre del negocio sembrado aparece en la barra.
  const businessName = process.env.QUICKCITA_E2E_BUSINESS_NAME;
  if (businessName) {
    await expect(page.getByText(businessName)).toBeVisible();
  }
});

test("credenciales incorrectas muestran el error genérico, sin redirigir", async ({ page }) => {
  await page.goto("/login");

  await page.getByLabel("Correo").fill(EMAIL!);
  await page.getByLabel("Contraseña").fill("esto-no-es-la-contraseña-correcta");
  await page.getByRole("button", { name: "Ingresar" }).click();

  // `getByRole("alert")` a secas matchea DOS elementos en cualquier
  // página de Next.js: nuestro ErrorBanner Y el
  // `#__next-route-announcer__` que Next inyecta para accesibilidad
  // (anuncia navegaciones a lectores de pantalla, siempre vacío aquí
  // porque no hubo navegación) — se filtra por texto para apuntar al
  // nuestro sin ambigüedad.
  const errorBanner = page.getByRole("alert").filter({ hasText: "Correo o contraseña incorrectos." });
  await expect(errorBanner).toBeVisible();
  await expect(page).toHaveURL(/\/login$/);
});
