import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [svelte()],
  build: {
    // Inside the Python package, so `titularr serve` finds it and the wheel includes it.
    outDir: "../src/titularr/web",
    emptyOutDir: true,
    // The page's Content-Security-Policy allows only files, not inlined data: URLs.
    assetsInlineLimit: 0,
  },
  // `npm run dev` with `titularr serve` running next to it.
  server: { proxy: { "/api": "http://127.0.0.1:8778" } },
});
