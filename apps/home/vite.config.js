import { defineConfig } from "vite";

export default defineConfig({
  assetsInclude: ["**/*.mesh"],
  build: {
    target: "es2022",
    // Every file by its own hashed name, so a small one isn't folded into the script.
    assetsInlineLimit: 0,
  },
  test: { include: ["src/**/*.test.js"] },
});
