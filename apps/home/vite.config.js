import { defineConfig } from "vite";

export default defineConfig({
  assetsInclude: ["**/*.mesh"],
  build: {
    target: "es2022",
    // The home page, and the small page a phone opens to send us a video of the space.
    rolldownOptions: { input: ["index.html", "video.html"] },
    // Every file by its own hashed name, so a small one isn't folded into the script.
    assetsInlineLimit: 0,
  },
  test: { include: ["src/**/*.test.js"] },
});
