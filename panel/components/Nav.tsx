"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";

import { apiFetch } from "@/lib/client-api";
import { describeError } from "@/lib/error-messages";

const LINKS = [
  { href: "/services", label: "Servicios" },
  { href: "/staff", label: "Profesionales" },
  { href: "/appointments", label: "Citas" },
  { href: "/settings", label: "Configuración" },
];

/** Nav compartida de las 5 páginas autenticadas. Horizontal en desktop;
 * en mobile colapsa a un botón de menú para evitar scroll horizontal con
 * 4 links + nombre del negocio + "Cerrar sesión" en 375px (REGLA #0 de
 * frontend-senior). */
export function Nav({ businessName }: { businessName: string }) {
  const pathname = usePathname();
  const router = useRouter();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState<string | null>(null);

  async function handleLogout() {
    setLoggingOut(true);
    setLogoutError(null);
    try {
      await apiFetch<void>("/auth/logout", { method: "POST" });
      router.push("/login");
      router.refresh();
    } catch (err) {
      setLogoutError(describeError(err));
      setLoggingOut(false);
    }
  }

  return (
    <header className="border-b border-border bg-surface">
      <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
        <span className="truncate text-sm font-semibold text-text" title={businessName}>
          {businessName}
        </span>

        <nav aria-label="Principal" className="hidden items-center gap-1 sm:flex">
          {LINKS.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              aria-current={pathname.startsWith(link.href) ? "page" : undefined}
              className={[
                "rounded-md px-3 py-2 text-sm font-medium transition-colors duration-150",
                pathname.startsWith(link.href)
                  ? "bg-primary-soft text-primary"
                  : "text-text-muted hover:bg-slate-100 hover:text-text",
              ].join(" ")}
            >
              {link.label}
            </Link>
          ))}
          <button
            type="button"
            onClick={handleLogout}
            disabled={loggingOut}
            className="cursor-pointer rounded-md px-3 py-2 text-sm font-medium text-text-muted hover:bg-slate-100 hover:text-text disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loggingOut ? "Cerrando..." : "Cerrar sesión"}
          </button>
        </nav>

        <button
          type="button"
          onClick={() => setMobileOpen((open) => !open)}
          aria-expanded={mobileOpen}
          aria-label="Abrir menú"
          className="cursor-pointer rounded-md p-2 text-text hover:bg-slate-100 sm:hidden"
        >
          <svg viewBox="0 0 20 20" fill="currentColor" className="h-5 w-5" aria-hidden="true">
            <path
              fillRule="evenodd"
              d="M3 5.75A.75.75 0 0 1 3.75 5h12.5a.75.75 0 0 1 0 1.5H3.75A.75.75 0 0 1 3 5.75Zm0 4.5A.75.75 0 0 1 3.75 9.5h12.5a.75.75 0 0 1 0 1.5H3.75a.75.75 0 0 1-.75-.75Zm0 4.5A.75.75 0 0 1 3.75 14h12.5a.75.75 0 0 1 0 1.5H3.75a.75.75 0 0 1-.75-.75Z"
              clipRule="evenodd"
            />
          </svg>
        </button>
      </div>

      {mobileOpen && (
        <nav aria-label="Principal (móvil)" className="flex flex-col gap-1 border-t border-border px-4 py-2 sm:hidden">
          {LINKS.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              onClick={() => setMobileOpen(false)}
              aria-current={pathname.startsWith(link.href) ? "page" : undefined}
              className={[
                "rounded-md px-3 py-2 text-sm font-medium",
                pathname.startsWith(link.href) ? "bg-primary-soft text-primary" : "text-text-muted",
              ].join(" ")}
            >
              {link.label}
            </Link>
          ))}
          <button
            type="button"
            onClick={handleLogout}
            disabled={loggingOut}
            className="cursor-pointer rounded-md px-3 py-2 text-left text-sm font-medium text-text-muted disabled:opacity-60"
          >
            {loggingOut ? "Cerrando..." : "Cerrar sesión"}
          </button>
        </nav>
      )}

      {logoutError && (
        <div role="alert" className="border-t border-danger/30 bg-danger-soft px-4 py-2 text-xs text-danger sm:px-6">
          {logoutError}
        </div>
      )}
    </header>
  );
}
