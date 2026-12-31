import { defineConfig } from "@playwright/test";
import base from "../playwright.config";

const port = process.env.E2E_PORT;
if (!port) throw Error("Choose an isolated E2E_PORT");
const staff = process.env.STAFF_LOGIN === "true";
export default defineConfig({
  ...base,
  testDir: ".",
  testMatch: staff ? /staff\.console\.ts$/ : /admin\.spec\.ts$/,
  projects: [{ name: "chromium" }],
  use: { ...base.use, trace: "off" },
  webServer: {
    cwd: process.cwd(),
    command: `pnpm exec vite --host 127.0.0.1 --port ${port} --strictPort`,
    url: `http://127.0.0.1:${port}`,
    env: { VITE_NEON_AUTH_URL: "", STAFF_LOGIN: String(staff) },
    reuseExistingServer: false,
  },
});
