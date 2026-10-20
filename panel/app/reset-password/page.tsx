import type { Metadata } from "next";

import { ResetPasswordForm } from "@/components/ResetPasswordForm";

export const metadata: Metadata = {
  title: "Restablecer contraseña — QuickCita",
};

export default async function ResetPasswordPage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string }>;
}) {
  const { token } = await searchParams;

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="w-full max-w-sm rounded-xl border border-border bg-surface p-8 shadow-sm">
        <h1 className="text-lg font-semibold text-text">QuickCita</h1>
        <p className="mt-1 text-sm text-text-muted">Elige tu nueva contraseña.</p>
        <div className="mt-6">
          <ResetPasswordForm token={token ?? null} />
        </div>
      </div>
    </div>
  );
}
