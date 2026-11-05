// SPDX-License-Identifier: AGPL-3.0-only
/// <reference types="vitest/config" />
import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The panel is a static SPA served by FastAPI on the same origin (ADR-0005); in development the
// Vite server proxies the panel API to the local backend.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8790",
      "/healthz": "http://127.0.0.1:8790",
    },
  },
  build: { outDir: "dist", sourcemap: false },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
    // K2 runs on a shared, loaded host: give a slow but passing test room, and leave half the cores to the
    // rest of the machine instead of one jsdom worker per core (P11 review r2).
    testTimeout: 30_000,
    hookTimeout: 30_000,
    maxWorkers: "50%",
  },
});
