import type { Page } from "@playwright/test";
import { resolve } from "node:path";

export async function captureUX(page: Page, name: string) {
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({
    path: resolve(import.meta.dirname, "screenshots/ux-one-path", name + ".png"),
    animations: "disabled",
  });
}
