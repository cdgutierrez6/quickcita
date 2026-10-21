"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Field } from "@/components/Field";
import { apiFetch } from "@/lib/client-api";
import { describeError } from "@/lib/error-messages";
import type { LoginRequest, LoginResponse } from "@/lib/types";

export function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await apiFetch<LoginResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password } satisfies LoginRequest),
      });
      // `router.refresh()` fuerza al layout del grupo (panel) (Server
      // Component) a volver a pedir `GET /auth/me` con la cookie recién
      // seteada — sin esto, el Router Cache de Next podría servir la
      // versión ya redirigida a /login.
      router.push("/services");
      router.refresh();
    } catch (err) {
      // 401 (credenciales inválidas) y 429 (rate limit) llegan aquí como
      // ApiError — describeError ya aplica el mensaje GENÉRICO que nunca
      // distingue "email no existe" de "contraseña incorrecta" (mismo
      // principio que application/auth_service.py::authenticate).
      setError(describeError(err));
      setSubmitting(false);
    }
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
      <Field
        label="Contraseña"
        type="password"
        name="password"
        autoComplete="current-password"
        required
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        disabled={submitting}
      />

      <Button type="submit" loading={submitting} className="mt-2 w-full">
        {submitting ? "Ingresando..." : "Ingresar"}
      </Button>

      <Link
        href="/forgot-password"
        className="text-center text-sm font-medium text-primary hover:text-primary-hover"
      >
        ¿Olvidaste tu contraseña?
      </Link>
    </form>
  );
}
