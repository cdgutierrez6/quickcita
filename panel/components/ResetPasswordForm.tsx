"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Field } from "@/components/Field";
import { apiFetch } from "@/lib/client-api";
import { describeError } from "@/lib/error-messages";
import type { PasswordResetConfirmRequest } from "@/lib/types";

const MIN_PASSWORD_LENGTH = 8;

/** Formulario de `/reset-password?token=...`. `token` llega ya resuelto
 * desde el Server Component de la página (misma técnica que
 * `AppointmentsFilters` recibe `status`/`from`/`to` ya extraídos de
 * `searchParams` — evita necesitar `useSearchParams()` + un boundary
 * `<Suspense>` solo para leer un query param). */
export function ResetPasswordForm({ token }: { token: string | null }) {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!token) {
    return (
      <div className="flex flex-col gap-4">
        <ErrorBanner message="Este enlace no es válido. Solicita uno nuevo desde la página de inicio de sesión." />
        <Link
          href="/forgot-password"
          className="text-center text-sm font-medium text-primary hover:text-primary-hover"
        >
          Solicitar un nuevo enlace
        </Link>
      </div>
    );
  }
  // TypeScript no retiene el narrowing de `token: string | null` dentro
  // de la closure de `handleSubmit` definida más abajo (solo lo aplica en
  // el cuerpo inmediato de la función) — se captura explícito en un
  // `const` para que `apiFetch` reciba `string`, no `string | null`.
  const resetToken = token;

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);

    if (password.length < MIN_PASSWORD_LENGTH) {
      setError(`La contraseña debe tener al menos ${MIN_PASSWORD_LENGTH} caracteres.`);
      return;
    }
    if (password !== confirmPassword) {
      setError("Las contraseñas no coinciden.");
      return;
    }

    setSubmitting(true);
    try {
      await apiFetch<void>("/auth/password-reset/confirm", {
        method: "POST",
        body: JSON.stringify({
          token: resetToken,
          new_password: password,
        } satisfies PasswordResetConfirmRequest),
      });
      // `invalid_reset_token` (token inválido/expirado/usado) y cualquier
      // otro error llegan como ApiError y se muestran arriba — solo el
      // camino feliz redirige.
      router.push("/login?reset=success");
    } catch (err) {
      setError(describeError(err));
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate>
      {error && <ErrorBanner message={error} />}

      <Field
        label="Contraseña nueva"
        type="password"
        name="password"
        autoComplete="new-password"
        required
        minLength={MIN_PASSWORD_LENGTH}
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        disabled={submitting}
      />
      <Field
        label="Confirma la contraseña"
        type="password"
        name="confirmPassword"
        autoComplete="new-password"
        required
        minLength={MIN_PASSWORD_LENGTH}
        value={confirmPassword}
        onChange={(event) => setConfirmPassword(event.target.value)}
        disabled={submitting}
      />

      <Button type="submit" loading={submitting} className="mt-2 w-full">
        {submitting ? "Guardando..." : "Restablecer contraseña"}
      </Button>
    </form>
  );
}
