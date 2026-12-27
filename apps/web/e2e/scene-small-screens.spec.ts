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

    const history = page.getByRole("button", { name: "History" });
    const over = [
      improve,
      history,
      page.locator(".scan-status"),
      page.getByRole("button", { name: "Cutaway" }),
      page.getByRole("button", { name: "Reset camera" }),
    ];
    const boxes = await Promise.all(over.map(box));
    boxes.forEach((a, i) => {
      for (const b of boxes.slice(i + 1)) expect(apart(a, b)).toBe(true);
    });
    const controls = [
      page.getByRole("button", { name: "Play" }),
      page.locator(".track"),
      page.getByRole("button", { name: "Now", exact: true }),
    ];
    const row = await Promise.all(controls.map(box));
    row.forEach((a, i) => {
      expect(a.x + a.width).toBeLessThanOrEqual(width);
      for (const b of row.slice(i + 1)) expect(apart(a, b)).toBe(true);
    });
    // Every control is big enough for a finger.
    const small = await page.evaluate(() =>
      [...document.querySelectorAll("button, header a")]
        .filter((e) => e.checkVisibility() && !e.closest(".track"))
        .map((e) => [e.textContent, e.getBoundingClientRect()] as const)
        .filter(([, r]) => r.width < 43.5 || r.height < 43.5)
        .map(([text]) => text),
    );
    expect(small).toEqual([]);

    // The history opens on request, inside the screen, and closes again.
    await expect(history).toHaveAttribute("aria-expanded", "false");
    await history.click();
    const sheet = page.locator(".scan-list section");
    await expect(sheet.locator("time").first()).toBeVisible();
    const opened = await box(sheet);
    expect(opened.x).toBeGreaterThanOrEqual(0);
    expect(opened.x + opened.width).toBeLessThanOrEqual(width);
    expect(opened.y + opened.height).toBeLessThanOrEqual(height);
    await page.keyboard.press("Escape");
    await expect(sheet).toBeHidden();
    await expect(history).toHaveAttribute("aria-expanded", "false");
  });
