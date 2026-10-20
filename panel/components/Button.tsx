"use client";

import { type ButtonHTMLAttributes, forwardRef } from "react";

type Variant = "primary" | "secondary" | "danger" | "ghost";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  loading?: boolean;
}

const VARIANT_CLASSES: Record<Variant, string> = {
  primary:
    "bg-primary text-white hover:bg-primary-hover focus-visible:outline-primary disabled:bg-primary/60",
  secondary:
    "bg-white text-text border border-border hover:bg-slate-50 focus-visible:outline-primary disabled:text-text-muted",
  danger:
    "bg-danger text-white hover:bg-red-700 focus-visible:outline-danger disabled:bg-danger/60",
  ghost:
    "bg-transparent text-text-muted hover:bg-slate-100 focus-visible:outline-primary",
};

/** Botón base del panel — siempre `cursor-pointer`, siempre un estado de
 * loading explícito que deshabilita el botón (REGLA de frontend-senior:
 * nunca dejar que un doble-click dispare dos mutaciones). */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "primary", loading = false, disabled, className = "", children, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={[
        "inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-medium",
        "transition-colors duration-150 cursor-pointer disabled:cursor-not-allowed disabled:opacity-70",
        "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2",
        VARIANT_CLASSES[variant],
        className,
      ].join(" ")}
      {...rest}
    >
      {loading && (
        <span
          aria-hidden="true"
          className="h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent"
        />
      )}
      {children}
    </button>
  );
});
