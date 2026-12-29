// With the home dev server on port 5397, run heavy node concepts/shoot.mjs from apps/home.
import { chromium } from "@playwright/test";
import { fileURLToPath } from "node:url";
import config from "../playwright.config.js";

// Pass letters (for example, "efg") to regenerate only the selected directions.
const letters = process.argv[2] ?? "abcdefg";
if (!/^[a-g]+$/.test(letters)) throw Error("Choose letters a through g");

const browser = await chromium.launch(config.use.launchOptions);
try {
  for (const [size, width, height, deviceScaleFactor] of [
    ["phone", 393, 852, 2],
    ["desktop", 1440, 900, 1],
  ]) {
    // The reduced-motion view holds the opening composition indefinitely on slow GPUs.
    const page = await browser.newPage({
      viewport: { width, height },
      deviceScaleFactor,
      hasTouch: size === "phone",
      reducedMotion: "reduce",
    });
    const errors = [];
    page.on("pageerror", (e) => {
      console.error(e);
      errors.push(e);
    });
    page.setDefaultTimeout(120000);
    for (const id of letters) {
      await page.goto(`http://127.0.0.1:5397/concepts/${id}.html`);
      await page.waitForSelector("body[data-ready]");
      await page.evaluate(() => document.fonts.ready);
      if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth))
        throw Error("Horizontal overflow");
      if (
        "efg".includes(id) &&
        (await page.evaluate(() => document.documentElement.scrollHeight > innerHeight))
      )
        throw Error("Comparison exceeds viewport height");
      const path = fileURLToPath(new URL(`shots/${id}-${size}.png`, import.meta.url));
      const png = await page.screenshot({ path, timeout: 120000 });
      if (
        png.readUInt32BE(16) !== width * deviceScaleFactor ||
        png.readUInt32BE(20) !== height * deviceScaleFactor
      )
        throw Error("Unexpected viewport size");
      if (errors.length) throw errors[0];
      console.info(id, size, png.readUInt32BE(16), png.readUInt32BE(20));
    }
    await page.close();
  }
} finally {
  await browser.close();
}
