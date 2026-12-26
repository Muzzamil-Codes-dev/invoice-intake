import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const API_URL = process.env.INVOICE_INTAKE_API_URL ?? "http://127.0.0.1:8010";

export default defineConfig(async ({ command, mode }) => {
  const plugins = [react()];

  // Loaded only for `npm run dev:mock`, so the mock can never reach a build.
  if (command === "serve" && mode === "mock") {
    const { mockApiPlugin } = await import("./mock/plugin.js");
    plugins.push(mockApiPlugin());
  }

  return {
    plugins,
    server: {
      host: "127.0.0.1",
      // The server compares Host with Origin to refuse other websites, so leave both alone.
      proxy: { "/api": { target: API_URL, changeOrigin: false } },
    },
    build: { outDir: "dist" },
    test: {
      environment: "jsdom",
      setupFiles: ["tests/setup.js"],
      include: ["tests/**/*.test.{js,jsx}"],
    },
  };
});
