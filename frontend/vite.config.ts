import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: { assetsInlineLimit: 0 }, // the server's safety rules allow only real files, not files packed into the CSS
  server: { proxy: { "/app": "http://127.0.0.1:8000" } }, // for `npm run dev`, next to `python manage.py serve`
});
