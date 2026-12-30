// Run heavy node apps/home/concepts/icons/round2/sheet.mjs from the repository root.
// Add --proof to enlarge the 1× renders in the temporary directory.
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";
import config from "../../../playwright.config.js";

async function openSheet(browser, deviceScaleFactor) {
  const page = await browser.newPage({
    viewport: { width: 1241, height: 1000 },
    deviceScaleFactor,
  });
  await page.goto(new URL("sheet.html", import.meta.url).href);
  await page.evaluate(async () => {
    await Promise.all([...document.images].map((image) => image.decode()));
    await document.fonts.ready;
    if (!document.fonts.check('700 20px "Instrument Sans"')) {
      throw new Error("Instrument Sans failed to load");
    }
  });
  return page;
}

async function proof(browser) {
  const page = await openSheet(browser, 1);
  // Sample the painted sheet. Enlarging the SVG directly would redraw its edges.
  const pixels = await page.screenshot();
  await page.evaluate(async (png) => {
    const sheet = new Image();
    sheet.src = "data:image/png;base64," + png;
    await sheet.decode();
    const icons = document.querySelectorAll(".small");
    const strip = document.createElement("canvas");
    strip.width = 19 * icons.length + 1;
    strip.height = 20;
    const ctx = strip.getContext("2d");
    ctx.fillStyle = "#0e0f0f";
    ctx.fillRect(0, 0, strip.width, strip.height);
    icons.forEach((icon, index) => {
      const { x, y } = icon.getBoundingClientRect();
      ctx.drawImage(sheet, x, y, 16, 16, 2 + 19 * index, 2, 16, 16);
    });
    strip.style.imageRendering = "pixelated";
    strip.style.width = strip.width * 12 + "px";
    document.body.replaceChildren(strip);
  }, pixels.toString("base64"));
  await page.locator("canvas").screenshot({ path: join(tmpdir(), "round2-16px.png") });
}

const browser = await chromium.launch(config.use.launchOptions);
try {
  const page = await openSheet(browser, 2);
  await page.locator("main").screenshot({
    path: fileURLToPath(new URL("sheet.png", import.meta.url)),
  });
  await page.close();
  if (process.argv.includes("--proof")) await proof(browser);
} finally {
  await browser.close();
}
