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
  const { scene } = await serveOffice(page);
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  await page.goto("/scene.html#" + scene.id);
  await expect(stage).toHaveAttribute("data-mesh", /^[1-9]/, { timeout: 60000 });
  await expect(canvas).toHaveAttribute("data-photo-at", /\d+/, { timeout: 60000 });
  await expect(canvas).toHaveAttribute("data-splats", /^[1-9]/, { timeout: 60000 });
  // The two walls the phone saw and the ceiling above them, from the mesh.
  await expect(stage).toHaveAttribute("data-walls", "2");
  await expect(stage).toHaveAttribute("data-ceiling", /^1\.[34]\d$/);
  // From the default view, outside both walls: both slabs and the ceiling cut the splats.
  await expect(canvas).toHaveAttribute("data-cut-splats", "3");
  const button = page.getByRole("button", { name: "Cutaway" });
  const shot = async (name: string) => {
    await page.waitForTimeout(shots ? 6000 : 500);
    if (shots) {
      mkdirSync(shots, { recursive: true });
      await page.screenshot({ path: resolve(shots, name + ".png") });
    }
    return canvas.screenshot();
  };
  const on = await shot("office-cutaway-on");
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "false");
  await expect(canvas).toHaveAttribute("data-cut-splats", "0");
  const off = await shot("office-cutaway-off");
  expect(on.equals(off)).toBe(false);
  // Swing round to look along the corner from the side, both ways.
  await canvas.focus();
  for (let i = 0; i < 4; i++) await page.keyboard.press("Shift+ArrowLeft");
  await shot("office-side-cutaway-off");
  await button.click();
  await shot("office-side-cutaway-on");
  expect(errors).toEqual([]);
});
