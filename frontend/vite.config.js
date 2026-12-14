import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", emptyOutDir: true },
  server: {
    port: 5173,
    proxy: {
      "/api":    "http://localhost:7779",
      "/ws":     { target: "ws://localhost:7779", ws: true },
      "/health": "http://localhost:7779",
      "/agents": "http://localhost:7779",
    },
  },
});
