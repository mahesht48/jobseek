import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Dev: `npm run dev` on :5173 proxies API calls to the FastAPI server on :8000.
// Prod: `npm run build` writes dist/, which FastAPI serves at http://127.0.0.1:8000/.
const api = "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: { "/api": api, "/ingest": api, "/evaluate": api },
  },
});
