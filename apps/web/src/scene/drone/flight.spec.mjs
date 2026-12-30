import { test, expect } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";

// Local API with its own empty test database and DRONE_SCANS=owner.
const out = process.env.DRONE_SHOTS;
const port = Number(process.env.DRONE_API_PORT);
test("Simulated drone paints the room, goes quiet and recovers", async ({ page, browser }) => {
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  async function routeLocal(p) {
    await p.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      url.port = String(port);
      await route.continue({ url: url.href });
    });
    await p.route(/^https?:\/\/(?!127\.0\.0\.1[:/])/, (route) => route.abort());
  }
  await routeLocal(page);
  const sender = spawn(
    "uv",
    [
      "run",
      "python",
      "-m",
      "sim.drone",
      "--port",
      String(port),
      "--frames",
      "28",
      "--pause-at",
      "22",
    ],
    { cwd: "../../tools/live", stdio: ["ignore", "pipe", "inherit"] },
  );
  const done = once(sender, "exit");
  try {
    const line = createInterface({ input: sender.stdout });
    const [title] = await Promise.race([once(line, "line"), done]);
    expect(title).toMatch(/^Simulated scene.html#/);
    const path = "/" + title.split(" ")[1];
    await page.goto(path);
    const mobile = await browser.newPage({
      viewport: { width: 390, height: 844 },
      deviceScaleFactor: 2,
      isMobile: true,
    });
    await routeLocal(mobile);
    await mobile.goto(new URL(path, page.url()).href);
    await expect(mobile.locator(".drone-compact small")).toBeVisible();
    await expect(mobile.locator(".flight-panel .preview img")).toBeVisible();
    await expect
      .poll(async () => Number(await mobile.locator(".stage").getAttribute("data-keyframes")))
      .toBeGreaterThanOrEqual(6);
    await paints(mobile);
    if (out) await mobile.screenshot({ path: out + "/mobile.png" });
    await mobile.close();
    const panel = page.locator(".flight-panel");
    await expect(panel.getByRole("status")).toHaveText("Flying");
    await expect(panel.locator("h3 small")).toHaveText("Simulated");
    const stage = page.locator(".stage");
    await expect
      .poll(async () => Number(await stage.getAttribute("data-keyframes")))
      .toBeGreaterThanOrEqual(6);

    await paints(page);
    await expect(panel.locator(".preview img")).toBeVisible();
    await panel.getByRole("button", { name: "Enlarge Neo 2" }).click();
    await expect(panel.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(panel.getByRole("dialog")).toBeHidden();
    if (out) await page.screenshot({ path: out + "/flight.png" });
    await expect(panel.getByRole("status")).toHaveText("Flying");
    await paints(page);
    await expect(panel.getByRole("status")).toHaveText("Stale", { timeout: 25000 });
    if (out) await page.screenshot({ path: out + "/stale.png" });
    await expect(panel.getByRole("status")).toHaveText("Lost");
    await expect(panel.getByRole("status")).toHaveText("Flying");
    await expect
      .poll(async () => Number(await stage.getAttribute("data-keyframes")))
      .toBeGreaterThan(22);
    expect(errors).toEqual([]);
    expect((await done)[0]).toBe(0);
    if (out) {
      const video = page.video();
      await page.close();
      if (video) await video.saveAs(out + "/flight.webm");
    }
  } finally {
    if (sender.exitCode === null) sender.kill();
  }
});

// A populated store does not prove the GPU actually painted the stage.
// Sample the rendered page, away from the header, sidebar and floating controls.
async function paints(page) {
  const stage = page.locator(".stage canvas");
  await expect
    .poll(async () => Number(await stage.getAttribute("data-real-textured")))
    .toBeGreaterThan(0);
  // Each measured grid fits its own JPEG. Subdividing each into dozens of
  // projectors starves distant surfaces while the nearest ones keep changing.
  await expect
    .poll(() =>
      stage.evaluate(
        (canvas) =>
          Number(canvas.dataset.realCells) <= Number(canvas.parentElement.dataset.keyframes),
      ),
    )
    .toBe(true);
  await expect
    .poll(async () => {
      const box = await stage.boundingBox();
      if (!box) return false;
      // Crop after capture. Chromium briefly crops the whole video stream
      // when the compositor itself is asked for a clipped screenshot.
      const bytes = await page.screenshot();
      return page.evaluate(
        async ({ b64, box }) => {
          const img = new Image();
          img.src = "data:image/png;base64," + b64;
          await img.decode();
          const target = document.createElement("canvas");
          target.width = img.width;
          target.height = img.height;
          const ctx = target.getContext("2d");
          ctx.drawImage(img, 0, 0);
          const scale = img.width / window.innerWidth;
          const pixels = ctx.getImageData(
            box.x * scale,
            (box.y + box.height * 0.2) * scale,
            box.width * scale,
            box.height * 0.65 * scale,
          ).data;
          let marker = false,
            warm = 0;
          for (let i = 0; i < pixels.length; i += 4) {
            const [r, g, b] = [pixels[i], pixels[i + 1], pixels[i + 2]];
            if (g > 175 && b > 170 && r < 100) marker = true;
            if (r > 150 && r > g && g > b) warm++;
            // Require an area of furniture, not just a first coloured triangle.
            if (marker && warm > pixels.length / 4 / 100) return true;
          }
          return false;
        },
        { b64: bytes.toString("base64"), box },
      );
    })
    .toBe(true);
}
