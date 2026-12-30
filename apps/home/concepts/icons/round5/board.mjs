// heavy node apps/home/concepts/icons/round5/board.mjs [--proof]
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";
import config from "../../../playwright.config.js";

async function render(browser, scale, path) {
  const page = await browser.newPage({
    viewport: { width: 1116, height: 876 },
    deviceScaleFactor: scale,
  });
  await page.goto(new URL("board.html", import.meta.url).href);
  await page.evaluate(async () => {
    await Promise.all([...document.images].map((img) => img.decode()));
    const faces = await document.fonts.load('700 20px "Instrument Sans"');
    if (!faces.length) throw new Error("Header font missing");
    await document.fonts.ready;
  });
  const png = await page.locator("main").screenshot({ path });
  if (scale === 1) {
    // Sample the actual 16 px renders before enlarging with nearest-neighbour sampling.
    await page.evaluate(async (data) => {
      const raster = new Image();
      raster.src = "data:image/png;base64," + data;
      await raster.decode();
      const canvas = document.createElement("canvas");
      canvas.width = 576;
      canvas.height = 576;
      const context = canvas.getContext("2d");
      context.imageSmoothingEnabled = false;
      document.querySelectorAll('img[width="16"]').forEach((img, i) => {
        const { x, y } = img.getBoundingClientRect();
        context.drawImage(
          raster,
          x,
          y,
          16,
          16,
          192 * (i % 3) + 16,
          192 * Math.floor(i / 3) + 16,
          160,
          160,
        );
      });
      document.body.replaceChildren(canvas);
    }, png.toString("base64"));
    await page.locator("canvas").screenshot({ path: join(tmpdir(), "round5-tabs.png") });
  }
  await page.close();
}

const browser = await chromium.launch(config.use.launchOptions);
try {
  await render(browser, 2, fileURLToPath(new URL("board.png", import.meta.url)));
  if (process.argv.includes("--proof"))
    await render(browser, 1, join(tmpdir(), "round5-proof.png"));
} finally {
  await browser.close();
}
