import { defineConfig } from "vite";
export default defineConfig({
  // Keep the browser origin and Host identical through the local dev proxy.
  // FastAPI's TrustedHost and cross-origin protections remain enabled.
  server: {
    host: "127.0.0.1", port: 5173, strictPort: true,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: false },
      "/health": { target: "http://127.0.0.1:8000", changeOrigin: false }
    }
  },
  esbuild: { jsx: "automatic" },
  build: { outDir: "dist", emptyOutDir: true }
});
