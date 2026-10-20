import type { Metadata } from "next";

import { LoginForm } from "@/components/LoginForm";

export const metadata: Metadata = {
  title: "Iniciar sesión — QuickCita",
};

export default function LoginPage() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="w-full max-w-sm rounded-xl border border-border bg-surface p-8 shadow-sm">
        <h1 className="text-lg font-semibold text-text">QuickCita</h1>
        <p className="mt-1 text-sm text-text-muted">Panel de administración</p>
        <div className="mt-6">
          <LoginForm />
        </div>
      </div>
    </div>
  );
}
