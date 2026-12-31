// From apps/home, after building the site, run
// heavy node scripts/models/posters.mjs
// Build again to publish the new WebPs.
import { writeFile } from "node:fs/promises";
import { chromium } from "@playwright/test";
import { preview } from "vite";

async function capture(browser, viewport, width, height) {
  const page = await browser.newPage({
    viewport,
    deviceScaleFactor: 2,
    reducedMotion: "no-preference",
  });
  // Use the first completed 2D copy, before either the orbit or the
  // aircraft advances. Ignore the empty copies while the room loads.
  await page.addInitScript(
    ({ width, height }) => {
      const ctx = CanvasRenderingContext2D.prototype;
      const copy = ctx.drawImage;
      ctx.drawImage = function (...args) {
        copy.apply(this, args);
        const source = this.canvas;
        if (source.id !== "c-hero" || document.getElementById("poster").style.opacity !== "0")
          return;
        ctx.drawImage = copy;
        const out = document.createElement("canvas");
        out.width = width;
        out.height = height;
        const c = out.getContext("2d", { alpha: false });
        c.fillStyle = getComputedStyle(document.body).backgroundColor;
        c.fillRect(0, 0, width, height);
        // Invert the poster's centred contain fit, including the phone's
        // vertical margins. Preserve the live camera and its projection.
        const scale = Math.max(width / source.width, height / source.height);
        const w = source.width * scale,
          h = source.height * scale;
        c.imageSmoothingQuality = "high";
        c.drawImage(source, (width - w) / 2, (height - h) / 2, w, h);
        window.firstFrame = out.toDataURL("image/webp", 0.92);
      };
    },
    { width, height },
  );
  const errors = [];
  page.on("console", (m) => {
    if (m.text().includes("Studio model unavailable")) errors.push(m.text());
  });
  await page.goto("http://127.0.0.1:5386/");
  await page.waitForFunction(() => window.firstFrame, null, { timeout: 60000 });
  const url = await page.evaluate(() => window.firstFrame);
  await page.close();
  if (errors.length || !url.startsWith("data:image/webp;base64,"))
    throw Error(errors.join("\n") || "WebP unavailable");
  return Buffer.from(url.split(",")[1], "base64");
}

const server = await preview({ preview: { host: "127.0.0.1", port: 5386, strictPort: true } });
try {
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
    args: [
      "--use-gl=angle",
      "--use-angle=swiftshader",
      "--enable-unsafe-swiftshader",
      "--ignore-gpu-blocklist",
      "--num-raster-threads=4",
    ],
  });
  try {
    const desktop = await capture(browser, { width: 1440, height: 900 }, 1600, 940);
    const phone = await capture(browser, { width: 393, height: 852 }, 800, 845);
    await writeFile("models/poster.webp", desktop);
    await writeFile("models/poster-s.webp", phone);
  } finally {
    await browser.close();
  }
} finally {
  server.httpServer.close();
}
