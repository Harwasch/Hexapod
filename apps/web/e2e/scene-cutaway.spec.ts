import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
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
  for (const name of ["Mesh", "Cameras", "Live"])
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
  await expect(canvas).toHaveAttribute("data-tiles", String(tiles), { timeout: 60000 });
  await expect(canvas).toHaveAttribute("data-patches", "0");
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
  const on = await shot("office-cutaway-on");
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "false");
  await expect(canvas).toHaveAttribute("data-cut-splats", "0");
  const off = await shot("office-cutaway-off");
  expect(on.equals(off)).toBe(false);
  await button.click();
  await expect(canvas).toHaveAttribute("data-cut-splats", "3");
  expect((await shot("restored")).equals(on)).toBe(true);
  // Orbit while enabled. Only one of the two walls still faces the camera.
  await canvas.focus();
  for (let i = 0; i < 4; i++) await page.keyboard.press("Shift+ArrowLeft");
  await expect(canvas).toHaveAttribute("data-cut-splats", "2");
  await shot("office-side-cutaway-on");
  expect(errors).toEqual([]);
});
