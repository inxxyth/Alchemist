/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  // Relative asset URLs let the enterprise review and app builds run from a
  // subpath or reverse proxy without rebuilding.
  base: "./",
  plugins: [react()],
  build: {
    rollupOptions: {
      input: {
        review: "enterprise-review.html",
        app: "enterprise-app.html",
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
    },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
