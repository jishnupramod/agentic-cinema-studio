import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// In dev, the studio server (`studio --no-open`) is proxied. Open the dev URL once with ?key=<key>
// so the HttpOnly cookie is set on the proxied origin.
const server = "http://127.0.0.1:8787";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/studio/static", emptyOutDir: true },
  server: { proxy: { "/api": server, "/media": server } },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
