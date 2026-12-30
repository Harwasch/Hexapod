import { expect, test, type Page } from "@playwright/test";
import { place, shot } from "./clarityFixture";
import { days } from "./lineFixture";
import { seekTo } from "./timelineAxis";

// The line under a place (Dec 28 2026): one thin strip that grows when it is used.
test.use({ trace: "off" });
const errors: string[] = [];
test.beforeEach(({ page }) => {
  errors.length = 0;
  page.on("pageerror", (e) => errors.push(e.message));
});
test.afterEach(() => expect(errors).toEqual([]));

const track = (page: Page) => page.locator(".track");
const height = async (page: Page) => (await page.locator(".line-dock").boundingBox())!.height;
const knob = (page: Page) => page.locator(".knob");
const stage = (page: Page) => page.locator(".stage");

async function open(page: Page, width: number, tall: number, options = {}) {
  await page.setViewportSize({ width, height: tall });
  const made = await days(page, options);
  await page.goto("/scene.html#" + made.scene.id);
  await expect(track(page)).toHaveAttribute("data-lanes", "3");
  return made;
}

for (const [name, width, tall] of [
  ["desktop", 1440, 850],
  ["tablet", 820, 1180],
  ["phone", 390, 844],
] as const)
  test(
    name + ": thin until used, three devices, and it closes when the model is touched",
    async ({ page }) => {
      await open(page, width, tall);
      expect(await height(page)).toBeLessThanOrEqual(60);
      await shot(page, "line-" + name);
      const box = (await track(page).boundingBox())!;
      await page.mouse.click(box.x + box.width * 0.6, box.y + box.height - 24);
      await expect.poll(() => height(page)).toBeGreaterThan(150);
      for (const label of ["People and pets", "Changes", "iPhone", "Door camera", "Room camera"])
        await expect(page.locator(".line-name", { hasText: label })).toBeVisible();
      await expect(stage(page)).toHaveAttribute("data-at", /^\d+$/);
      await shot(page, "line-open-" + name);
      await page.mouse.click(width / 3, 300);
      await expect.poll(() => height(page)).toBeLessThanOrEqual(60);
      await shot(page, "line-past-" + name);
      await page.getByRole("button", { name: "Now", exact: true }).click();
      await expect(stage(page)).toHaveAttribute("data-at", "now");
      await expect(page.getByRole("button", { name: "Now", exact: true })).toHaveCount(0);
      // Nothing is wider than the page.
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
    },
  );

test("one phone's line fits the window: the page never scrolls", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 800 });
  const { state } = await place(page, { stopped: true });
  await page.goto("/scene.html#" + (state.scene as { id: string }).id);
  await expect(track(page)).toHaveAttribute("data-lanes", "1");
  const over = () => page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
  expect(await over()).toBe(0);
  const dock = (await page.locator(".line-dock").boundingBox())!;
  expect(dock.y + dock.height).toBeLessThanOrEqual(800);
});

test("dragging the handle looks back without opening the line", async ({ page }) => {
  await open(page, 1440, 850);
  const from = (await knob(page).boundingBox())!;
  const box = (await track(page).boundingBox())!;
  const y = from.y + from.height / 2;
  await page.mouse.move(from.x + 14, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.3, y, { steps: 8 });
  await page.mouse.up();
  await expect(stage(page)).toHaveAttribute("data-at", /^\d+$/);
  expect(await height(page)).toBeLessThanOrEqual(60);
  // The drag's end is not a press of Play.
  await expect(page.locator(".play")).toHaveAccessibleName("Play");
});

test("a stack opens under the mouse, says what each mark is, and goes there", async ({ page }) => {
  const { events } = await open(page, 1440, 850);
  await page.getByRole("button", { name: "Expand timeline" }).click();
  await expect(page.locator(".line-name").first()).toHaveCSS("opacity", "1");
  const mark = page.getByRole("button", { name: "Jump to Pet entered" });
  const box = (await mark.boundingBox())!;
  await page.mouse.move(box.x + box.width - 2, box.y + 10);
  await expect(page.locator(".mark[data-fanned]")).toHaveCount(4);
  await mark.hover();
  const card = page.locator(".line-card");
  await expect(card).toContainText("Pet entered");
  await expect(card).toContainText("Room camera");
  await shot(page, "line-stack", true);
  await mark.click();
  const at = Date.parse(events[3]!.time);
  await expect(stage(page)).toHaveAttribute("data-at", String(at));
  await expect(page.locator(".line-when")).toContainText("Pet entered");
});

test("pointing at a scan shows the room as it was photographed", async ({ page }) => {
  const { noon } = await open(page, 1440, 850);
  const axis = JSON.parse((await track(page).getAttribute("data-axis"))!) as number[][];
  const [, , x0, x1] = axis[0]!;
  expect(axis[0]![0]).toBeLessThanOrEqual(noon - 13 * 86_400_000);
  const box = (await track(page).boundingBox())!;
  await page.mouse.move(box.x + box.width * (x0! + 0.6 * (x1! - x0!)), box.y + 42);
  await expect(page.locator(".line-card img")).toBeVisible();
  await expect(page.locator(".line-card")).toContainText("iPhone");
  await shot(page, "line-picture", true);
});

test("a short scan inside a camera's day is snapped to, and shows its options", async ({
  page,
}) => {
  const { scans } = await open(page, 1440, 850, { short: true });
  const scan = scans.at(-1)!;
  const axis = JSON.parse((await track(page).getAttribute("data-axis"))!) as number[][];
  const at = Date.parse(scan.startedAt);
  const [t0, t1, x0, x1] = axis.find((s) => at >= s[0]! && at <= s[1]!)!;
  const box = (await track(page).boundingBox())!;
  const x = box.x + box.width * (x0! + ((at - t0!) / (t1! - t0!)) * (x1! - x0!));
  await page.mouse.click(x + 3, box.y + box.height / 2);
  await expect(stage(page)).toHaveAttribute("data-at", String(Date.parse(scan.stoppedAt)));
  await expect(page.getByRole("button", { name: "Scan options" })).toBeVisible();
});

test("what the line shows is this browser's choice", async ({ page }) => {
  await open(page, 1440, 850);
  await page.getByRole("button", { name: "Expand timeline" }).click();
  await page.getByRole("button", { name: "What the line shows" }).click();
  await shot(page, "line-show");
  await page.getByRole("switch", { name: "Changes" }).click();
  await page.getByRole("switch", { name: "Door camera" }).click();
  await expect(track(page)).toHaveAttribute("data-lanes", "2");
  await expect(page.locator(".mark.changes")).toHaveCount(0);
  await expect(page.locator(".mark.people")).toHaveCount(4);
  await page.reload();
  await expect(track(page)).toHaveAttribute("data-lanes", "2");
});

test("Play runs through the days, stops at marks and ends at now", async ({ page }) => {
  test.setTimeout(90_000);
  const { noon, events } = await open(page, 1440, 850);
  await seekTo(page, noon + 55 * 60_000);
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect(stage(page)).toHaveAttribute("data-at", String(Date.parse(events[5]!.time)));
  await expect(page.locator(".line-when")).toContainText("Camera view changed");
  await expect(stage(page)).toHaveAttribute("data-at", "now", { timeout: 40_000 });
  await expect(page.locator(".play")).toHaveAccessibleName("Play");
});

test("the scan under the handle can be deleted, and undone", async ({ page }) => {
  const { noon, deleted } = await open(page, 1440, 850);
  await seekTo(page, noon - 13 * 86_400_000 + 30_000);
  await page.getByRole("button", { name: "Scan options" }).click();
  await shot(page, "line-options");
  await page.getByRole("button", { name: "Delete scan" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.getByRole("button", { name: "Undo" })).toBeVisible();
  expect(deleted).toHaveLength(1);
  await expect(stage(page)).toHaveAttribute("data-at", "now");
});

test("the keys move, step between marks and play", async ({ page }) => {
  const { events } = await open(page, 1440, 850);
  const slider = page.getByRole("slider", { name: "Time" });
  await slider.focus();
  await page.keyboard.press("ArrowDown");
  await expect(stage(page)).toHaveAttribute("data-at", String(Date.parse(events[6]!.time)));
  await page.keyboard.press("ArrowLeft");
  await expect
    .poll(async () => Number(await stage(page).getAttribute("data-at")))
    .toBeLessThan(Date.parse(events[6]!.time));
  await page.keyboard.press("End");
  await expect(stage(page)).toHaveAttribute("data-at", "now");
});

test("a finger opens a stack first, then picks from it", async ({ browser }) => {
  const context = await browser.newContext({
    hasTouch: true,
    viewport: { width: 390, height: 844 },
  });
  const page = await context.newPage();
  await open(page, 390, 844);
  await page.getByRole("button", { name: "Expand timeline" }).tap();
  await expect(page.locator(".line-name").first()).toHaveCSS("opacity", "1");
  const mark = page.getByRole("button", { name: "Jump to Pet left" });
  await mark.tap();
  await expect(mark).toHaveAttribute("data-fanned", "true");
  await expect(stage(page)).toHaveAttribute("data-at", "now");
  await page.getByRole("button", { name: "Jump to Person entered" }).tap();
  await expect(page.locator(".line-when")).toContainText("Person entered");
  await context.close();
});

test("live: the handle is live and the line ends at Live", async ({ page }) => {
  await open(page, 1440, 850, { track: true });
  await expect(page.locator(".knob.live")).toBeVisible();
  await expect(page.locator(".scan-status")).toHaveText("Live");
  await shot(page, "line-live");
});
