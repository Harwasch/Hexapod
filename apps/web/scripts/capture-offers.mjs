#!/usr/bin/env node
/** Start this worktree's Vite server separately on a dedicated port, then:
 * node apps/web/scripts/capture-offers.mjs http://127.0.0.1:5198 /absolute/screenshot/directory
 * No backend needed: all offer writes are intercepted, never sent to a real API.
 */
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";
import { chromium } from "@playwright/test";

const base = process.argv[2] ?? "http://127.0.0.1:5198";
const output = resolve(process.argv[3] ?? "apps/web/test-results/offers");
await mkdir(output, { recursive: true });
const browser = await chromium.launch();
try {
  const context = await browser.newContext({ reducedMotion: "reduce", deviceScaleFactor: 1 });
  await context.route("**/api/v1/offers/**", (route) =>
    route.fulfill({ status: 202, json: { status: "received" } }),
  );
  const page = await context.newPage();
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
    for (const [path, name] of [
      ["/offers", "offers"],
      ["/offers/restoration", "restoration"],
      ["/offers/zone-0", "zone-0"],
    ]) {
      await page.goto(new URL(path, base).href);
      await page.getByRole("heading", { level: 1 }).waitFor();
      await page.evaluate(() => document.fonts.ready);
      const destination = resolve(output, `${name}-${width}.png`);
      await page.screenshot({ path: destination, fullPage: true });
      console.info(destination);
    }
  }
} finally {
  await browser.close();
}
