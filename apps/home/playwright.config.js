import { defineConfig, devices } from "@playwright/test";

const port = process.env.E2E_PORT ?? "5183";
// Software WebGL, as in apps/web/playwright.config.ts.
const launchOptions = {
  executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
  args: [
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
    "--ignore-gpu-blocklist",
  ],
};

// Runs against the built site, as it is published.
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  timeout: 180_000,
  use: { baseURL: `http://127.0.0.1:${port}`, launchOptions },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
    { name: "tablet", use: { viewport: { width: 820, height: 1180 }, hasTouch: true } },
    {
      name: "phone",
      use: { ...devices["iPhone 15"], browserName: "chromium", deviceScaleFactor: 1 },
    },
  ],
  webServer: {
    command: `pnpm build && pnpm exec vite preview --host 127.0.0.1 --strictPort --port ${port}`,
    env: { VITE_GEOAPIFY_KEY: "a-key" }, // the tests answer for Geoapify
    url: `http://127.0.0.1:${port}`,
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
