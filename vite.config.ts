import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import pkg from "./package.json";

// Tauri serves the built files from ../dist
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // The update popup compares the running build with the published version.
  // Keep both values in the bundle so a packaged app knows what it is.
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version || "0.0.0"),
    __BUILD_TIME__: JSON.stringify(new Date().toISOString()),
  },
  clearScreen: false,
  server: {
    port: 5273,
    strictPort: true,
  },
  build: {
    target: ["es2021", "chrome105", "safari15"],
    outDir: "dist",
  },
});
