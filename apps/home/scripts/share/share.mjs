// Makes public/share.jpg, the picture a shared link shows, from card.html:
//   node scripts/share/share.mjs   (PLAYWRIGHT_CHROMIUM_EXECUTABLE if Playwright has no browser of its own)
import { chromium } from "@playwright/test";

const at = (path) => new URL(path, import.meta.url);
const browser = await chromium.launch({
  executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
});
const page = await browser.newPage({ viewport: { width: 1200, height: 630 } });
await page.goto(at("card.html").href, { waitUntil: "load" });
await page.evaluate(() => document.fonts.ready);
await page.screenshot({ path: at("../../public/share.jpg").pathname, type: "jpeg", quality: 86 });
await browser.close();
