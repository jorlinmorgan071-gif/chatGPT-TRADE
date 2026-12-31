import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import path from "node:path";

const projectRoot = import.meta.dirname;

// The dev server proxies API calls to the local Moneypulator backend so the
// browser talks same-origin (no CORS required in development). Configure the
// backend address with MONEYPULATOR_API_URL (default http://127.0.0.1:8000).
const apiTarget = process.env.MONEYPULATOR_API_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
        // SSE support (GET /api/v1/market/stream): no compression and no
        // buffering — http-proxy must pass the streaming response through
        // untouched or the browser connection drops mid-stream.
        configure: (proxy) => {
          proxy.on("proxyReq", (proxyReq) => {
            proxyReq.setHeader("Accept-Encoding", "identity");
          });
        },
      },
      "/health": { target: apiTarget, changeOrigin: true },
    },
  },
  // `vite preview` (production build) needs the same proxy as the dev
  // server — used by e2e/perf.mjs to measure the production bundle against
  // the real platform.
  preview: {
    port: 4173,
    strictPort: true,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on("proxyReq", (proxyReq) => {
            proxyReq.setHeader("Accept-Encoding", "identity");
          });
        },
      },
      "/health": { target: apiTarget, changeOrigin: true },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    include: ["src/**/*.test.{ts,tsx}"],
  },
  resolve: {
    alias: { "@": path.resolve(projectRoot, "./src") },
  },
});
