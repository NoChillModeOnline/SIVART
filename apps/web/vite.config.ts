import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development the API runs on 8000; in production FastAPI serves this build from the same origin.
const API = "http://127.0.0.1:8000";
const API_PATHS = ["/session", "/skills", "/runs", "/status", "/artifacts", "/health"];

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    // Fail if 5173 is taken instead of quietly moving to another port: the owner expects one address.
    strictPort: true,
    proxy: Object.fromEntries(API_PATHS.map((path) => [path, API])),
  },
  build: { outDir: "dist", sourcemap: false },
  test: {
    include: ["src/**/*.test.{ts,tsx}"], // e2e/*.spec.ts belongs to Playwright, not Vitest
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
