import { defineConfig } from "@playwright/test";
import shared from "../../../playwright.config.ts";

const port = Number(process.env.E2E_PORT);
if (!port || !process.env.DRONE_API_PORT) throw Error("Choose local E2E_PORT and DRONE_API_PORT");
export default defineConfig({
  ...shared,
  testDir: ".",
  testMatch: "flight.spec.mjs",
  projects: [
    { name: "pictures", grepInvert: /two owners/ },
    {
      name: "decisions",
      grep: /two owners/,
      use: {
        deviceScaleFactor: 1,
        video: process.env.DRONE_SHOTS ? { mode: "on", size: { width: 1280, height: 800 } } : "off",
      },
    },
  ],
  webServer: {
    command: "pnpm exec vite --host 127.0.0.1 --port " + port + " --strictPort",
    cwd: process.cwd(),
    url: "http://127.0.0.1:" + port,
    reuseExistingServer: false,
    env: { VITE_NEON_AUTH_URL: "" },
  },
  use: {
    ...shared.use,
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 2,
    trace: "off",
    video: "off",
  },
});
