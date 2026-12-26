import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const API_TARGET = process.env.VITE_API_TARGET ?? "http://127.0.0.1:8530";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5185,
    proxy: {
      "/api": API_TARGET,
    },
  },
});
