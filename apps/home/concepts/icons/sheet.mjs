// From the repository root, run heavy node apps/home/concepts/icons/sheet.mjs
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";
import config from "../../playwright.config.js";

const browser = await chromium.launch(config.use.launchOptions);
try {
  const page = await browser.newPage({
    viewport: { width: 1025, height: 900 },
    deviceScaleFactor: 2,
  });
  await page.goto(new URL("sheet.html", import.meta.url).href);
  await page.evaluate(async () => {
    await Promise.all([...document.images].map((image) => image.decode()));
    await document.fonts.ready;
    if (!document.fonts.check('700 20px "Instrument Sans"')) {
      throw new Error("Instrument Sans failed to load");
    }
  });
  await page.locator("main").screenshot({
    path: fileURLToPath(new URL("sheet.png", import.meta.url)),
  });
} finally {
  await browser.close();
}
