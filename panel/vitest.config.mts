import react from "@vitejs/plugin-react";
import path from "path";
import { fileURLToPath } from "url";
import { defineConfig } from "vitest/config";

const rootDir = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": rootDir,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./tests/setup.ts"],
    globals: true,
    css: false,
    // Solo `tests/*.test.tsx` (Vitest + RTL, componentes). `e2e/*.spec.ts`
    // es de Playwright (otro test runner, otro `test` global incompatible
    // con este) — sin excluirlo explícito, Vitest lo recoge igual por el
    // glob default de Vite y revienta con "test.skip() can only be called
    // inside test, describe block or fixture" (pasó de verdad en esta
    // sesión al correr `npm test`).
    include: ["tests/**/*.test.{ts,tsx}"],
    exclude: ["e2e/**", "node_modules/**"],
  },
});
