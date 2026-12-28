import { expect, test } from "@playwright/test";
import { deviceScaleFactor, place, progress, shot } from "./clarityFixture";
import { seekTo } from "./timelineAxis";

test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor, trace: "off" });

const MIN = 60000;

test("a recording scan says Live only while its phone sends, else Waiting for phone", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { state } = await place(page, { track: true });
  state.lastChangeAt = new Date().toISOString();
  await page.goto("/scene.html#" + state.scene.id);
  const status = page.locator(".scan-status");
  await expect(status).toHaveAttribute("data-step", "live");
  await expect(status).toHaveText("Live");
  await expect(status.locator("i.pulse")).toHaveCount(1);
  // The timeline's Now pulses with it, and says nothing about quiet.
  const now = page.getByRole("button", { name: "Now", exact: true });
  await expect(now).toHaveAttribute("data-arriving", "true");
  await expect(page.getByText(/No new data since/)).toHaveCount(0);
  await shot(page, "live");
  expect(errors).toEqual([]);
});

test("no phone in the room reads Waiting for phone, not No sensors", async ({ page }) => {
  const { state } = await place(page);
  await page.goto("/scene.html#" + state.scene.id);
  const status = page.locator(".scan-status");
  await expect(status).toHaveAttribute("data-step", "waiting");
  await expect(status).toHaveText("Waiting for phone");
  await expect(page.getByText("No sensors")).toHaveCount(0);
});

test("after Stop the step bar walks the build; failures are words", async ({ page }) => {
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { state } = await place(page, { stopped: true });
  state.progress = progress("uploading", 0.42);
  await page.goto("/scene.html#" + state.scene.id);
  const status = page.locator(".scan-status");
  await expect(status).toHaveAttribute("data-step", "uploading");
  await expect(status.locator('li[data-state="current"]')).toHaveText("Uploading 42%");
  await expect(status.locator("li")).toHaveText([
    "Uploading 42%",
    "Aligning photos",
    "First model",
    "Final model",
    "Ready",
  ]);
  // No quality choice and nothing to improve while it builds.
  await expect(page.getByRole("button", { name: /^(Fast|High|Max)/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Higher quality/ })).toHaveCount(0);
  await shot(page, "uploading");
  state.progress = progress("meshing", 0.5, {
    stages: ["aligning", "first", "final"],
    stage: "final",
    stageFraction: 0.3,
    remainingS: 290,
    pace: "running",
  });
  await expect(status.locator('li[data-state="current"]')).toHaveText(
    "Final model 30% · 5\u00a0min\u00a0left",
  );
  await expect(status.locator('li[data-state="done"]')).toHaveText([
    "Uploading",
    "Aligning photos",
    "First model",
  ]);
  await shot(page, "processing");
  state.progress = progress("failed", null, { failedStep: "meshing", error: "Too few photos" });
  await expect(status).toHaveAttribute("data-step", "failed");
  await expect(status).toHaveText("Mesh failed");
  await shot(page, "failed");
  // Finished: polling stops.
  const reads = () => state.reads.filter((p) => p.endsWith("/progress")).length;
  const settled = reads();
  await page.waitForTimeout(4500);
  expect(reads()).toBe(settled);
  expect(errors).toEqual([]);
});

test("Ready offers Higher quality: priced options, a focus area, then the bar follows the job", async ({
  page,
}) => {
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { state } = await place(page, { stopped: true });
  state.progress = progress("texturing", 0.8);
  await page.goto("/scene.html#" + state.scene.id);
  const status = page.locator(".scan-status");
  await expect(status.locator('li[data-state="current"]')).toHaveText("Final model 80%");
  state.progress = progress("ready");
  await expect(status).toHaveAttribute("data-step", "ready");
  await expect(status).toHaveText("Ready");
  await shot(page, "ready");
  const region = page.getByRole("region", { name: "Improve scan" });
  await region.getByRole("button", { name: /Higher quality/ }).click();
  const panel = region.getByRole("group", { name: "Higher quality" });
  await expect(panel.getByRole("button")).toHaveText([
    "More detail$1–325 min",
    "Sharper texture$0.5–1.512 min",
    "Focus area$1–430 min",
  ]);
  await panel.getByRole("button", { name: /Focus area/ }).click();
  await expect(panel.getByRole("group", { name: "Radius" }).getByRole("button")).toHaveText([
    "1 m",
    "2 m",
    "4 m",
  ]);
  await shot(page, "make-it-better");
  await panel.getByRole("button", { name: "2 m", exact: true }).click();
  await expect(panel).toBeHidden();
  const post = state.calls.find((c) => c.path.endsWith("/improve"));
  expect(post?.method).toBe("POST");
  // The view's orbit centre, in scene metres.
  expect(post?.body).toEqual({ option: "area", focus: { center: [0, 0.9, 0], radiusM: 2 } });
  await expect(status).toHaveAttribute("data-step", "aligning");
  await expect(status.locator('li[data-state="current"]')).toHaveText("Aligning photos");
  await expect(region).toBeHidden();
  state.progress = { ...state.progress, improve: progress("ready") };
  await expect(status).toHaveText("Ready");
  await expect(region.getByRole("button", { name: /Higher quality/ })).toBeVisible();
  expect(errors).toEqual([]);
});

test("the timeline collapses a quiet gap, plays across it and seeks real times", async ({
  page,
}) => {
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { state, now } = await place(page, { stopped: true });
  await page.goto("/scene.html#" + state.scene.id);
  const gaps = page.locator(".track .gap");
  // The 40 minute quiet stretch and the 2 minutes since the last change.
  await expect(gaps).toHaveCount(2);
  await expect(gaps.nth(0)).toHaveText("40 min");
  await expect(gaps.nth(1)).toHaveText("2 min");
  const track = (await page.locator(".track").boundingBox())!;
  const widths = await gaps.evaluateAll((all) => all.map((g) => g.getBoundingClientRect().width));
  for (const w of widths) expect(w).toBeCloseTo(track.width * 0.04, 0);
  // Busy stretches fill the rest in proportion: 10 and 8 minutes.
  const intervals = await page
    .locator(".scan-interval")
    .evaluateAll((all) => all.map((g) => g.getBoundingClientRect().width));
  expect(intervals[0]! / intervals[1]!).toBeCloseTo(10 / 8, 1);
  expect(intervals[0]! + intervals[1]!).toBeGreaterThan(track.width * 0.85);
  // Quiet: grey Now and when data last came.
  const nowButton = page.getByRole("button", { name: "Now", exact: true });
  await expect(nowButton).toHaveAttribute("data-arriving", "false");
  const last = new Date(now - 2 * MIN).toLocaleTimeString("en-GB", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
  });
  await expect(page.getByText("No new data since " + last)).toBeVisible();
  await shot(page, "timeline-gap");
  // A seek in the middle of the gap still asks for that real instant.
  const box = (await gaps.nth(0).boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, track.y + track.height / 2);
  const stage = page.locator(".stage");
  await expect(stage).toHaveAttribute("data-at", /^\d+$/);
  const at = Number(await stage.getAttribute("data-at"));
  expect(at).toBeGreaterThan(now - 50 * MIN);
  expect(at).toBeLessThan(now - 10 * MIN);
  // Play from just before the gap: it jumps to the next busy stretch at once.
  await seekTo(page, now - 50 * MIN - 500);
  await expect
    .poll(async () => Number(await stage.getAttribute("data-at")))
    .toBeLessThan(now - 50 * MIN);
  await page.getByRole("button", { name: "Play" }).click();
  await expect
    .poll(async () => Number(await stage.getAttribute("data-at")), { timeout: 10000 })
    .toBeGreaterThanOrEqual(now - 10 * MIN);
  expect(errors).toEqual([]);
});
