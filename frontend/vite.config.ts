import { fileURLToPath } from "node:url"
import tailwindcss from "@tailwindcss/vite"
import { defineConfig } from "vite"

export default defineConfig({
  plugins: [tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    outDir: "../app/static/sdk",
    emptyOutDir: true,
    lib: {
      entry: "src/panel.tsx",
      name: "CPanelPanel",
      formats: ["iife"],
      fileName: () => "panel.js",
      cssFileName: "ui-sdk",
    },
  },
})
