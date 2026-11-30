import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { configDefaults } from "vitest/config";

// The Python package serves the built SPA from src/open_maestro/ui/static/
// (git-ignored, DN-3). `maestro --ui` listens on 7341 by default; override the
// dev proxy target with MAESTRO_UI_PORT when the console runs elsewhere.
const outDir = fileURLToPath(new URL("../src/open_maestro/ui/static", import.meta.url));
const apiPort = process.env.MAESTRO_UI_PORT ?? "7341";

export default defineConfig({
  base: "/",
  plugins: [react()],
  build: {
    outDir,
    emptyOutDir: true,
    sourcemap: false,
    reportCompressedSize: true,
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: `http://127.0.0.1:${apiPort}`,
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    restoreMocks: true,
    // Playwright specs (ui/e2e) run under `npm run e2e`, never under Vitest.
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
});
