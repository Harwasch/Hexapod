#!/usr/bin/env node
/**
 * Captures the lab pages' poster frames (the first paint and LCP) from the real scene.
 *   node apps/web/scripts/lab-poster.mjs http://localhost:5173 [hillside|robot-eye ...]
 * Each page is opened with ?poster (opening frame, no overlay), screenshotted at phone
 * (780×1688) and wide (1600×1000) sizes, and re-encoded to WebP in the browser, so no image
 * tooling is needed. Output: apps/web/public/lab/<page>-{tall,wide}.webp
 */
import { writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const [base = "http://localhost:5173", ...pages] = process.argv.slice(2);
const out = fileURLToPath(new URL("../public/lab/", import.meta.url));
const sizes = {
  tall: { width: 390, height: 844, deviceScaleFactor: 2 },
  wide: { width: 1600, height: 1000, deviceScaleFactor: 1 },
};
// The robot's-eye frame is all fine grass, which WebP keeps only at a cost: lower quality keeps
// that poster near 65 kB, so it does not hold up the first paint on a slow phone.
const quality = { hillside: 0.74, "robot-eye": 0.4 };
const browser = await chromium.launch({
  args: ["--use-angle=vulkan", "--enable-features=Vulkan", "--ignore-gpu-blocklist"],
});
for (const page of pages.length ? pages : ["hillside", "robot-eye"]) {
  for (const [name, size] of Object.entries(sizes)) {
    const context = await browser.newContext({
      viewport: { width: size.width, height: size.height },
      deviceScaleFactor: size.deviceScaleFactor,
    });
    const tab = await context.newPage();
    await tab.goto(`${base}/lab/${page}/?poster&tier=high`);
    await tab.waitForFunction(
      () => window.__lab?.state === "live" || window.__lab?.state === "error",
      null,
      {
        timeout: 180_000,
      },
    );
    const state = await tab.evaluate(() => window.__lab);
    if (state?.state !== "live") throw new Error(`${page}: ${state?.error ?? "no scene"}`);
    await tab.waitForTimeout(500);
    const png = await tab.screenshot({ type: "png" });
    const webp = await tab.evaluate(
      async ([data, q]) => {
        const image = new Image();
        image.src = `data:image/png;base64,${data}`;
        await image.decode();
        const canvas = document.createElement("canvas");
        canvas.width = image.naturalWidth;
        canvas.height = image.naturalHeight;
        canvas.getContext("2d")?.drawImage(image, 0, 0);
        return canvas.toDataURL("image/webp", q).split(",")[1] ?? "";
      },
      [png.toString("base64"), quality[page] ?? 0.74],
    );
    const file = `${out}${page}-${name}.webp`;
    await writeFile(file, Buffer.from(webp, "base64"));
    console.info(file, Math.round((webp.length * 0.75) / 1024), "kB");
    await context.close();
  }
}
await browser.close();
