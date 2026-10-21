"use client";

import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Field } from "@/components/Field";
import { SuccessBanner } from "@/components/SuccessBanner";
import { apiFetch } from "@/lib/client-api";
import { describeError } from "@/lib/error-messages";
import type { PasswordResetRequestRequest } from "@/lib/types";

/** Formulario de `/forgot-password`. El backend SIEMPRE responde 202
 * exista o no el email (ver
 * `application/auth_service.py::request_password_reset`) — este
 * componente respeta esa decisión mostrando el MISMO mensaje genérico de
 * éxito sin importar el resultado real, para no reintroducir del lado
 * del cliente la distinción que el backend deliberadamente no expone. El
 * único caso que SÍ se distingue es un error real de transporte/rate
 * limit (429, red caída) — eso no revela nada sobre la cuenta, solo que
 * la propia request falló. */
export function ForgotPasswordForm() {
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState(false);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await apiFetch<void>("/auth/password-reset/request", {
        method: "POST",
        body: JSON.stringify({ email } satisfies PasswordResetRequestRequest),
      });
      setSubmitted(true);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSubmitting(false);
    }
  }

  if (submitted) {
    return (
      <div className="flex flex-col gap-4">
        <SuccessBanner
          message="Si ese correo está registrado, te enviamos un enlace para restablecer tu contraseña. Revisa tu bandeja de entrada (y la carpeta de spam)."
        />
        <Link
          href="/login"
          className="text-center text-sm font-medium text-primary hover:text-primary-hover"
        >
          Volver a iniciar sesión
        </Link>
      </div>
    );
  }

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate>
      {error && <ErrorBanner message={error} />}

      <Field
        label="Correo"
        type="email"
        name="email"
        autoComplete="username"
        required
        value={email}
        onChange={(event) => setEmail(event.target.value)}
        disabled={submitting}
      />

      <Button type="submit" loading={submitting} className="mt-2 w-full">
        {submitting ? "Enviando..." : "Enviar enlace de recuperación"}
      </Button>

      <Link
        href="/login"
        className="text-center text-sm font-medium text-primary hover:text-primary-hover"
      >
        Volver a iniciar sesión
      </Link>
    </form>
  );
}
