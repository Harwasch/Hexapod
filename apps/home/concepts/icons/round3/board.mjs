// From the repo root run heavy node apps/home/concepts/icons/round3/board.mjs
// Add --proof for the 1x sheet, magnified favicon pixels and a single-ink sheet in TMPDIR.
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { readFile } from "node:fs/promises";
import { chromium } from "@playwright/test";
import config from "../../../playwright.config.js";

async function shoot(browser, scale) {
  const page = await browser.newPage({
    viewport: { width: 1392, height: 832 },
    deviceScaleFactor: scale,
  });
  await page.goto(new URL("board.html", import.meta.url).href);
  await page.evaluate(() => Promise.all([...document.images].map((image) => image.decode())));
  return page;
}

async function proofs(browser) {
  const page = await shoot(browser, 1);
  const png = await page.screenshot({ path: join(tmpdir(), "earthling-board.png") });
  // Crop only the actual tab-size samples from a 1x screenshot before enlarging.
  await page.evaluate(async (data) => {
    const raster = new Image();
    raster.src = "data:image/png;base64," + data;
    await raster.decode();
    const canvas = document.createElement("canvas");
    canvas.width = 1200;
    canvas.height = 800;
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingEnabled = false;
    document.querySelectorAll("aside img:last-child").forEach((sample, i) => {
      const { x, y } = sample.getBoundingClientRect();
      ctx.drawImage(
        raster,
        x,
        y,
        16,
        16,
        (i % 6) * 200 + 20,
        Math.floor(i / 6) * 200 + 20,
        160,
        160,
      );
    });
    document.querySelector("main").remove();
    document.body.prepend(canvas);
  }, png.toString("base64"));
  await page.locator("canvas").screenshot({ path: join(tmpdir(), "earthling-tabs.png") });
  await page.route("**/*.svg", async (route) => {
    const svg = await readFile(new URL(route.request().url()), "utf8");
    await route.fulfill({
      contentType: "image/svg+xml",
      body: svg.replace(/#[0-9a-f]{6}/gi, "#fff3da"),
    });
  });
  await page.reload();
  await page.evaluate(() => Promise.all([...document.images].map((image) => image.decode())));
  await page.screenshot({ path: join(tmpdir(), "earthling-ink.png") });
}

const browser = await chromium.launch(config.use.launchOptions);
try {
  const page = await shoot(browser, 2);
  await page
    .locator("main")
    .screenshot({ path: fileURLToPath(new URL("board.png", import.meta.url)) });
  await page.close();
  if (process.argv.includes("--proof")) await proofs(browser);
} finally {
  await browser.close();
}
