import { expect, test, type Locator } from "@playwright/test";
import { place, progress } from "./clarityFixture";

/** The place page on phones and tablets (Dec 27 2026): the model leads, nothing overlaps. */
test.use({ trace: "off", hasTouch: true });

const box = async (at: Locator) => (await at.boundingBox())!;
const apart = (a: DOMRectLike, b: DOMRectLike) =>
  a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y;
interface DOMRectLike {
  x: number;
  y: number;
  width: number;
  height: number;
}

for (const [name, width, height, share] of [
  ["small phone", 360, 600, 0.5],
  ["phone", 390, 663, 0.55],
  ["phone on its side", 844, 340, 0.48],
  ["tablet", 820, 1106, 0.7],
] as const)
  test(name + ": the model leads and no control covers another", async ({ page }) => {
    await page.setViewportSize({ width, height });
    const { state } = await place(page, { stopped: true });
    state.progress = progress("ready");
    await page.goto("/scene.html#" + state.scene.id);
    const improve = page.getByRole("button", { name: "Higher quality" });
    await expect(improve).toBeVisible();
    const stage = await box(page.locator("main"));
    expect(stage.width * stage.height).toBeGreaterThan(share * width * height);

    const over = [
      improve,
      page.locator(".scan-status"),
      page.getByRole("button", { name: "Cutaway" }),
      page.getByRole("button", { name: "Reset camera" }),
    ];
    const boxes = await Promise.all(over.map(box));
    boxes.forEach((a, i) => {
      for (const b of boxes.slice(i + 1)) expect(apart(a, b)).toBe(true);
    });
    const controls = [
      page.locator(".track"),
      page.getByRole("button", { name: "What the line shows" }),
    ];
    const row = await Promise.all(controls.map(box));
    row.forEach((a, i) => {
      expect(a.x + a.width).toBeLessThanOrEqual(width);
      for (const b of row.slice(i + 1)) expect(apart(a, b)).toBe(true);
    });
    // Every control is big enough for a finger. A tap anywhere on the line opens it too, so
    // its small handle may stay small.
    const small = await page.evaluate(() =>
      [...document.querySelectorAll("button, header a")]
        .filter((e) => e.checkVisibility() && !e.closest(".track, .line-grip"))
        .map((e) => [e.textContent, e.getBoundingClientRect()] as const)
        .filter(([, r]) => r.width < 43.5 || r.height < 43.5)
        .map(([text]) => text),
    );
    expect(small).toEqual([]);

    // The line opens on request, closes again, and stays thin until then.
    const grip = page.getByRole("button", { name: "Expand timeline" });
    const dock = page.locator(".line-dock");
    expect((await box(dock)).height).toBeLessThanOrEqual(60);
    await grip.click();
    await expect.poll(async () => (await box(dock)).height).toBeGreaterThan(70);
    await page.getByRole("button", { name: "Shrink timeline" }).click();
    await expect.poll(async () => (await box(dock)).height).toBeLessThanOrEqual(60);
  });
