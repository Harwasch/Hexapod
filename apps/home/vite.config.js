import { defineConfig } from "vite";

export default defineConfig({
  assetsInclude: ["**/*.mesh"],
  build: {
    target: "es2022",
    // The home page, the small page a phone opens to send us a video of the space, and what
    // Cloudflare Pages answers an unknown address with (without it, the home page).
    rolldownOptions: { input: ["index.html", "video.html", "404.html"] },
    // Every file by its own hashed name, so a small one isn't folded into the script.
    assetsInlineLimit: 0,
  },
  test: { include: ["src/**/*.test.js"] },
});
