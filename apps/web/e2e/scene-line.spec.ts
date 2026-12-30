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
      for (const label of [
        "Activity",
        "Scans",
        "Door camera",
        "Room camera",
        "People",
        "Changes",
        "Alerts",
      ])
        await expect(page.locator(".line-name", { hasText: label })).toBeVisible();
      await expect(stage(page)).toHaveAttribute("data-at", /^\d+$/);
      await shot(page, "line-open-" + name);
      await page.mouse.click(width / 3, 300);
      await expect.poll(() => height(page)).toBeLessThanOrEqual(60);
      await expect(page.locator(".camera-list article:visible")).toHaveCount(0);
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

test("a dense interval offers each event and its camera, then goes there", async ({ page }) => {
  const { events } = await open(page, 1440, 850);
  await page.getByRole("button", { name: "Expand timeline" }).click();
  await expect(page.locator(".line-name").first()).toHaveCSS("opacity", "1");
  const mark = page.getByRole("button", { name: "Jump to Pet entered" });
  const bar = page.locator(".trace[data-row=people] > g").last();
  await bar.hover({ force: true });
  const card = page.locator(".line-card");
  await expect(card).toContainText(/Pet|Person/);
  await expect(card).toContainText(/Room camera|Door camera/);
  await bar.click({ force: true });
  await expect(page.locator(".event-choice button")).toHaveCount(4);
  await expect(mark).toContainText("Pet entered");
  await expect(mark).toContainText("Room camera");
  await shot(page, "line-stack", true);
  await mark.click();
  const at = Date.parse(events[3]!.time);
  await expect(stage(page)).toHaveAttribute("data-at", String(at));
  await expect(page.locator(".line-when")).toContainText("Pet entered");
});

test("pointing at a scan shows the room as it was photographed", async ({ page }) => {
  const { noon } = await open(page, 1440, 850);
  const start = Number(await track(page).getAttribute("data-start"));
  expect(start).toBeLessThanOrEqual(noon - 13 * 86400000);
  const box = (await track(page).boundingBox())!;
  await page.mouse.move(box.x + 1, box.y + 42);
  await expect(page.locator(".line-card img")).toBeVisible();
  await expect(page.locator(".line-card")).toContainText("iPhone");
  await shot(page, "line-picture", true);
});

test("a short scan inside a camera's day is snapped to, and shows its options", async ({
  page,
}) => {
  const { scans } = await open(page, 1440, 850, { short: true });
  const scan = scans.at(-1)!;
  const start = Number(await track(page).getAttribute("data-start"));
  const end = Number(await track(page).getAttribute("data-end"));
  const box = (await track(page).boundingBox())!;
  const x = box.x + (box.width * (Date.parse(scan.startedAt) - start)) / (end - start);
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
  await expect(page.locator(".trace[data-row=changes] > g")).toHaveCount(0);
  await expect(page.locator(".trace[data-row=people] > g")).toHaveCount(4);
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
  const undo = page.locator(".scene-undo");
  for (const [width, height] of [
    [1440, 900],
    [820, 1180],
    [390, 844],
    [360, 640],
    [844, 390],
  ] as const) {
    await page.setViewportSize({ width, height });
    await expect(undo).toBeInViewport({ ratio: 1 });
    for (const control of [page.locator(".line-dock"), page.locator(".room-controls")]) {
      if (await control.isVisible()) {
        const bottom = await undo.evaluate((node) => node.getBoundingClientRect().bottom);
        expect.soft(bottom, String(width)).toBeLessThanOrEqual((await control.boundingBox())!.y);
      }
    }
  }
});

test("the keys move, step between marks and play", async ({ page }) => {
  const { events } = await open(page, 1440, 850);
  const slider = page.getByRole("slider", { name: "Time" });
  await slider.focus();
  await page.keyboard.press("ArrowLeft");
  await expect(stage(page)).toHaveAttribute("data-at", String(Date.parse(events[6]!.time)));
  await page.keyboard.press("ArrowLeft");
  await expect
    .poll(async () => Number(await stage(page).getAttribute("data-at")))
    .toBeLessThan(Date.parse(events[6]!.time));
  await page.keyboard.press("End");
  await expect(stage(page)).toHaveAttribute("data-at", "now");
});

test("a finger opens overlapping events first, then picks one", async ({ browser }) => {
  const context = await browser.newContext({
    hasTouch: true,
    viewport: { width: 390, height: 844 },
  });
  const page = await context.newPage();
  await open(page, 390, 844);
  await page.getByRole("button", { name: "Expand timeline" }).tap();
  await expect(page.locator(".line-name").first()).toHaveCSS("opacity", "1");
  const mark = page.getByRole("button", { name: "Jump to Pet left" });
  await page.locator(".trace[data-row=people] > g").last().tap({ force: true });
  await expect(mark).toBeVisible();
  await expect(stage(page)).toHaveAttribute("data-at", "now");
  await page.getByRole("button", { name: "Jump to Person entered" }).tap();
  await expect(page.locator(".line-when")).toContainText("Person entered");
  await context.close();
});

test("live: the handle is live and the line ends at Live", async ({ page }) => {
  await open(page, 1440, 850, { track: true });
  await expect(page.locator(".knob.live")).toBeVisible();
  await expect(page.locator(".return-place")).toHaveText("Live");
  await expect(page.locator(".scan-status")).toHaveCount(0);
  await shot(page, "line-live");
  await page.getByRole("slider", { name: "Time", exact: true }).press("Home");
  const now = page.getByRole("button", { name: "Now", exact: true });
  await expect(now).toHaveText("Live");
  await expect(now.locator("i")).toHaveCount(0);
  await expect(now).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  await now.click();
  await expect(page.locator(".knob.live")).toBeVisible();
});

test("the strip owns Live and a single day is named once", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { state, scans } = await place(page, { track: true });
  // Anchor the fixture at midday so the assertion also holds at midnight.
  const noon = new Date().setHours(12, 0, 0, 0);
  await page.clock.setFixedTime(noon);
  for (const scan of scans) {
    scan.startedAt = new Date(noon - 10000).toISOString();
    if (scan.stoppedAt) scan.stoppedAt = new Date(noon - 5000).toISOString();
  }

  await page.goto("/scene.html#" + state.scene.id);
  await expect(page.locator(".knob.live")).toBeVisible();
  await expect(page.locator(".scan-status[data-step=live]")).toHaveCount(0);
  await expect(page.locator(".line").getByText("Today", { exact: true })).toHaveCount(1);
});

test("Activity counts each event once, zooms a selection, pans, fits and reorders", async ({
  page,
}) => {
  const { events } = await open(page, 1440, 900);
  const line = track(page);
  const span = () => line.evaluate((el) => Number(el.dataset.end) - Number(el.dataset.start));
  const total = await span();
  await expect(line.locator(".activity")).toHaveAttribute("data-count", String(events.length));
  await expect(line.locator(".activity")).toHaveAttribute("d", /v-22(?:M|$)/);
  await page.getByRole("button", { name: "Expand timeline" }).click();
  const drag = async (row: string, from: number, to: number) => {
    const b = (await line.locator('[data-row="' + row + '"]').boundingBox())!;
    await page.mouse.move(b.x + from * b.width, b.y + 8);
    await page.mouse.down();
    await page.mouse.move(b.x + to * b.width, b.y + 8, { steps: 5 });
    await page.mouse.up();
  };
  await drag("activity", 0.25, 0.75);
  await expect.poll(span).toBeLessThan(total * 0.51);
  expect(await span()).toBeGreaterThan(total * 0.49);
  const start = Number(await line.getAttribute("data-start"));
  await drag("people", 0.3, 0.5);
  await expect.poll(async () => Number(await line.getAttribute("data-start"))).toBeLessThan(start);
  await expect(page.getByRole("slider", { name: "Visible range" })).toBeVisible();
  await page.mouse.wheel(0, -500);
  await expect.poll(span).toBeLessThan(total / 4);
  await line.dblclick({ position: { x: 126, y: 16 } });
  await expect.poll(span).toBe(total);
  const time = page.getByRole("slider", { name: "Time", exact: true });
  await time.press("End");
  await time.press("ArrowLeft");
  const at = Number(await time.inputValue());
  expect(at).toBe(Math.max(...events.map((event) => Date.parse(event.time))));
  await time.press("Shift+ArrowLeft");
  await expect(time).toHaveValue(String(at - 1000));
  for (let i = 0; i < 16; i++) await time.press("ArrowUp");
  await expect.poll(span).toBe(1000);
  await page.getByRole("button", { name: "Fit", exact: true }).click();
  await expect.poll(span).toBe(total);
  await page.getByRole("button", { name: "What the line shows" }).click();
  await page.getByRole("button", { name: "Move Scans up" }).click();
  await expect(page.locator(".line-name").first()).toHaveText("Scans");
});

test("a pinch zooms the ruler, double tap fits it", async ({ browser }) => {
  const context = await browser.newContext({
    hasTouch: true,
    viewport: { width: 390, height: 844 },
  });
  try {
    const page = await context.newPage();
    await open(page, 390, 844);
    await page.getByRole("button", { name: "Expand timeline" }).tap();
    const span = () =>
      track(page).evaluate((el) => Number(el.dataset.end) - Number(el.dataset.start));
    const total = await span();
    const b = (await track(page).boundingBox())!;
    const session = await context.newCDPSession(page);
    for (const [type, distance] of [
      ["touchStart", 20],
      ["touchMove", 90],
      ["touchEnd", 0],
    ] as const) {
      await session.send("Input.dispatchTouchEvent", {
        type,
        touchPoints: distance
          ? [-1, 1].map((dir) => ({ x: b.x + b.width / 2 + dir * distance, y: b.y + 10 }))
          : [],
      });
    }
    await expect.poll(span).toBeLessThan(total / 3);
    await page.touchscreen.tap(b.x + 60, b.y + 10);
    await page.touchscreen.tap(b.x + 60, b.y + 10);
    await expect.poll(span).toBe(total);
  } finally {
    await context.close();
  }
});

test("past tiles require a nearby recorded frame and the room reclaims the rail", async ({
  page,
}) => {
  await open(page, 1440, 900, { track: true });
  const phone = page.locator('article[data-sensor="iPhone"]');
  await expect
    .poll(() => phone.locator("video").evaluate((v: HTMLVideoElement) => v.currentTime))
    .toBeGreaterThan(2);
  const slider = page.getByRole("slider", { name: "Time", exact: true });
  await slider.fill(String(Number(await slider.getAttribute("max")) - 100));
  await expect(phone.getByLabel("Replay")).toBeVisible();
  await expect(phone.locator("canvas")).toBeVisible();
  await slider.press("Home");
  await expect(phone).toBeHidden();
  await expect(stage(page)).toHaveCSS("width", "1440px");
  await slider.press("End");
  await expect(phone.locator("video")).toBeVisible();
});

test("landscape keeps the past beside the open timeline without any replays", async ({ page }) => {
  await open(page, 844, 390);
  await page.getByRole("slider", { name: "Time", exact: true }).press("Home");
  await expect(page.locator(".room")).toHaveAttribute("data-past", "true");
  await expect
    .poll(async () => {
      const room = await stage(page).boundingBox();
      const line = await page.locator(".line-dock").boundingBox();
      return !!room && !!line && room.x + room.width <= line.x;
    })
    .toBe(true);
});
