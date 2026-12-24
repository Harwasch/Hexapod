import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { captureUX } from "./sceneShots";
import { hasOffice, serveOffice } from "./officeFixture";

const shots = process.env.CUTAWAY_SHOTS;
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: shots ? 2 : 1 });

// The real Office place: one corner of a room, so no floor in the mesh.
test("cutaway opens the camera-facing walls and ceiling of the Office corner", async ({ page }) => {
  test.skip(!hasOffice(), "Needs the Office prod copy");
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error" && /WebGLProgram|shader error|frameUpdate error/i.test(m.text()))
      errors.push(m.text());
  });
  const { scene, elements } = await serveOffice(page);
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  await page.goto("/scene.html#" + scene.id);
  await expect(page.getByRole("button", { name: "Real", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  for (const name of ["Trail", "Live"])
    await page.locator("nav").getByRole("button", { name, exact: true }).click();
  const chunks = elements.filter((e) => e.layer === "mesh").length;
  const tiles = elements.filter((e) => e.class === "spz").length;
  await expect(stage).toHaveAttribute("data-mesh", String(chunks), { timeout: 60000 });
  await expect(canvas).toHaveAttribute("data-photo-at", /\d+/, { timeout: 60000 });
  await expect(canvas).toHaveAttribute("data-splats", /^[1-9]/, { timeout: 60000 });
  // The two walls the phone saw and the ceiling above them, from the mesh.
  await expect(stage).toHaveAttribute("data-walls", "2");
  await expect(stage).toHaveAttribute("data-ceiling", /^1\.[34]\d$/);
  // From the default view, outside both walls: both slabs and the ceiling cut the splats.
  await expect(canvas).toHaveAttribute("data-cut-splats", "3");
  // Isolate the splats. A shader change on Mesh, or a fading keyframe, must
  // not be enough to pass the pixel comparison.
  // Tiles whose photos were corrected on read give way to the photo patches,
  // so wait for whichever mix is drawn to stop changing.
  const drawnPhotos = () =>
    canvas.evaluate((c) => `${c.dataset.tiles}/${c.dataset.patches}/${c.dataset.splatSettled}`);
  let last = "";
  await expect
    .poll(
      async () => {
        const now = await drawnPhotos();
        const steady = now === last && now.endsWith("/true");
        last = now;
        return steady;
      },
      { timeout: 60000, intervals: [1500] },
    )
    .toBe(true);
  const [drawnTiles, drawnPatches] = last.split("/").map(Number);
  if (drawnTiles === undefined || drawnPatches === undefined) throw Error("Missing photo counts");
  expect(drawnTiles + drawnPatches).toBeGreaterThan(0);
  expect(drawnTiles).toBeLessThanOrEqual(tiles);
  const button = page.getByRole("button", { name: "Cutaway" });
  const shot = async (name: string) => {
    await expect(canvas).toHaveAttribute("data-splat-settled", "true", { timeout: 30000 });
    if (shots) {
      mkdirSync(shots, { recursive: true });
      await page.screenshot({ path: resolve(shots, name + ".png") });
    }
    // Exclude controls, especially the Cutaway button whose colour also changes.
    return canvas.screenshot({ style: "main > :not(.stage) {visibility:hidden !important}" });
  };
  // Fraction of pixels that differ by more than a little in any channel.
  // GPU sort order under load can shift a few splats, so no byte equality.
  const differ = (a: Buffer, b: Buffer) =>
    page.evaluate(
      async ([x, y]) => {
        const read = async (b64: string) => {
          const bitmap = await createImageBitmap(
            await (await fetch("data:image/png;base64," + b64)).blob(),
          );
          const c = new OffscreenCanvas(bitmap.width, bitmap.height);
          const g = c.getContext("2d")!;
          g.drawImage(bitmap, 0, 0);
          return g.getImageData(0, 0, c.width, c.height).data;
        };
        const [p, q] = await Promise.all([read(x), read(y)]);
        if (p.length !== q.length) return 1;
        // Both ImageData arrays contain complete RGBA pixels of equal length.
        let n = 0;
        for (let i = 0; i < p.length; i += 4)
          if (
            Math.abs(p[i]! - q[i]!) > 8 ||
            Math.abs(p[i + 1]! - q[i + 1]!) > 8 ||
            Math.abs(p[i + 2]! - q[i + 2]!) > 8
          )
            n++;
        return n / (p.length / 4);
      },
      [a.toString("base64"), b.toString("base64")] as const,
    );
  const on = await shot("office-cutaway-on");
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "false");
  await expect(canvas).toHaveAttribute("data-cut-splats", "0");
  const off = await shot("office-cutaway-off");
  const opened = await differ(on, off);
  expect(opened).toBeGreaterThan(0.02);
  await button.click();
  await expect(canvas).toHaveAttribute("data-cut-splats", "3");
  const restored = await differ(await shot("restored"), on);
  expect(restored).toBeLessThan(Math.min(0.01, opened / 5));
  // Orbit while enabled. Only one of the two walls still faces the camera.
  await canvas.focus();
  for (let i = 0; i < 4; i++) await page.keyboard.press("Shift+ArrowLeft");
  await expect(canvas).toHaveAttribute("data-cut-splats", "2");
  await shot("office-side-cutaway-on");
  // Frame the scanned corner without the overlays or a hovered control.
  await page.keyboard.press("Home");
  await page.mouse.move(490, 610);
  await page.mouse.down({ button: "right" });
  await page.mouse.move(565, 445);
  await page.mouse.move(565, 445); // End the pan with zero velocity to prevent coasting.
  await page.mouse.up({ button: "right" });
  await page.keyboard.press("=");
  await page.keyboard.press("=");
  await canvas.blur();
  await expect(canvas).toHaveAttribute("data-cut-splats", "3");
  await expect(canvas).toHaveAttribute("data-splat-settled", "true", { timeout: 30000 });
  await captureUX(page, "real-view-photo");
  expect(errors).toEqual([]);
});
