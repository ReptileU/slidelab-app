import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Собранная Mini App раздаётся тем же FastAPI, что и /api — относительные пути, без CORS.
export default defineConfig({
  plugins: [react()],
  base: "./",
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:8010" },
  },
  build: {
    target: "es2020",
    sourcemap: true,
    cssCodeSplit: false,
    rolldownOptions: {
      // Библиотеки отдельно: меняются редко и остаются в кэше между обновлениями приложения
      output: {
        codeSplitting: {
          groups: [{ name: "vendor", test: /node_modules[\\/](react|react-dom|scheduler|react-router|@tanstack)[\\/]/ }],
        },
      },
    },
  },
});
