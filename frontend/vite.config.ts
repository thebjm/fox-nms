import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Phase 1: relative /api/* requests proxy to the API container with no path rewrite,
// so /api/v1/health -> http://api-dev:8000/api/v1/health byte-identical.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.VITE_PROXY_TARGET ?? "http://api-dev:8000",
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: "jsdom",
    exclude: [
      "**/node_modules/**",
      "**/dist/**",
      "DashboardOverview.test.tsx",
    ],
  },
});
