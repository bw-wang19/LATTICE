import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api/labflow": {
        target: process.env.LATTICE_API_TARGET || "http://127.0.0.1:8000",
        changeOrigin: false,
      },
      "/api": process.env.LATTICE_API_TARGET || "http://127.0.0.1:8000",
      "/healthz": process.env.LATTICE_API_TARGET || "http://127.0.0.1:8000",
      "/docs": process.env.LATTICE_API_TARGET || "http://127.0.0.1:8000",
      "/openapi.json":
        process.env.LATTICE_API_TARGET || "http://127.0.0.1:8000",
    },
  },
  build: { chunkSizeWarningLimit: 750 },
});
