import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// base: "./" -- Streamlit serves this component's build output as static files
// from an arbitrary path, not from the site root, so asset URLs must be relative.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    outDir: "dist",
  },
  server: {
    port: 3001,
  },
});
