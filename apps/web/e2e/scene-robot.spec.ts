import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { expectSceneSelect } from "./sceneSelect";

/**
 * The Simulator's robot card: pick a robot, tap a start and a goal on the model, Run, and read
 * the result. Mocked API with the robot thread's synthetic room as the place's physics scene.
 */
const room = JSON.parse(
  readFileSync(
    new URL("../src/scene/simulator/physics/fixtures/room.json", import.meta.url),
    "utf8",
  ),
) as { objects: { id: string }[] };
const scene = {
  id: randomUUID(),
  name: "Living room",
  version: 2,
  createdAt: new Date().toISOString(),
};
const floor = {
  id: "agent:model:floor",
  layer: "agent/shell",
  class: "floor",
  pose: [0, -0.05, 0, 0, 0, 0, 1],
  bounds: [-4, -0.1, -4, 4, 0, 4],
  parts: [{ pose: [0, -0.05, 0, 0, 0, 0, 1], size: [8, 0.1, 8], color: 0x667788 }],
  provenance: "inferred",
  evidenceRefs: ["kf:1"],
  version: 2,
  createdAt: new Date(0).toISOString(),
  supersededAt: null,
};

/** A loose box, 6 x 8 x 12 cm, on the floor of the first room. */
const loose = {
  ...floor,
  id: "agent:model:box",
  layer: "agent/small",
  class: "box",
  pose: [-0.6, 0.06, 0.9, 0, 0, 0, 1],
  bounds: [-0.63, 0, 0.86, -0.57, 0.12, 0.94],
  parts: [{ pose: [-0.6, 0.06, 0.9, 0, 0, 0, 1], size: [0.06, 0.12, 0.08], color: 0xe0703a }],
};
const corners = [-0.63, -0.57].flatMap((x) =>
  [-0.94, -0.86].flatMap((y) => [0, 0.12].flatMap((z) => [x, y, z])),
);
const withBox = {
  ...room,
  objects: [
    ...room.objects.map((o) => ({ ...o, movable: false })),
    { id: loose.id, movable: true, mass: 0.4, friction: 0.6, version: 2, parts: [corners] },
  ],
};

async function serve(page: Page, physics: boolean, modelled = true, box = false) {
  let asked = 0;
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/snapshot"))
      return route.fulfill({
        json: {
          scene,
          sensors: [],
          elements: modelled ? [floor, ...(box ? [loose] : [])] : [],
          events: [],
        },
      });
    if (path.endsWith("/agent"))
      return route.fulfill({
        json: { versions: modelled ? [{ version: 2 }] : [], tasks: [], steps: [] },
      });
    if (path.endsWith("/sim/manifest"))
      // The first read of a place queues its conversion and says so.
      return !physics
        ? route.fulfill({ status: 404, json: { code: "not_scanned" } })
        : asked++ === 0
          ? route.fulfill({ status: 404, json: { code: "sim_pending" } })
          : route.fulfill({ json: box ? withBox : room });
    if (path.endsWith("/token")) return route.fulfill({ status: 503, json: {} });
    if (path.endsWith(scene.id)) return route.fulfill({ json: scene });
    return route.fulfill({ json: [] });
  });
}

async function openControls(page: Page) {
  await page.locator("nav[aria-label=View]").getByRole("button", { name: "Simulate" }).click();
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Model and robot" }).click();
}

async function chooseSpots(page: Page) {
  const card = page.getByRole("region", { name: "Robot" });
  const canvas = page.locator(".stage canvas");
  await card.getByRole("button", { name: "Start" }).click();
  await expect(page.getByRole("dialog", { name: "Model and robot" })).toBeHidden();
  // The phone refits the room. Project the same clear floor through the
  // current camera. Both spots are visible through the doorway even when
  // the plain scan includes the near wall, and stay clear of the crate.
  const tap = async (x: number, z: number) => {
    const position = await canvas.evaluate(
      (el, point) => {
        const { sceneBench } = window as unknown as {
          sceneBench: { project: (point: number[]) => [number, number, number] };
        };
        const [u, v] = sceneBench.project(point);
        const { width, height } = el.getBoundingClientRect();
        return { x: ((1 + u) * width) / 2, y: ((1 - v) * height) / 2 };
      },
      [x, 0, z],
    );
    await canvas.click({ position });
  };
  await tap(-0.25, -1.95);
  await expect(page.locator(".picking")).toHaveText("Goal");
  await tap(0.4, -1.2);
}

test("on a phone the panel yields to the two taps, then returns to Run", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 663 });
  await serve(page, true);
  await page.goto("/scene.html#" + scene.id);
  await openControls(page);
  const panel = page.getByRole("dialog", { name: "Model and robot" });
  const card = panel.getByRole("region", { name: "Robot" });
  await expect(panel).toBeVisible();
  await chooseSpots(page);
  await expect(panel).toBeVisible();
  await expect(card.getByRole("button", { name: "Run" })).toBeEnabled();
  await expect(card.getByText("Simulated")).toBeInViewport();
});

test("a robot drives to a tapped goal and reports how it went", async ({ page }) => {
  test.setTimeout(200_000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await serve(page, true);
  await page.goto("/scene.html#" + scene.id);
  await openControls(page);
  const card = page.getByRole("region", { name: "Robot" });
  await expect(card).toBeVisible({ timeout: 20_000 });
  await expect(card.getByText("Simulated")).toBeVisible();
  await expect(card.getByRole("radio", { name: /Pick up/ })).toBeDisabled();
  const chooser = card.getByRole("combobox", { name: "Robot" });
  await expectSceneSelect(chooser);
  const run = card.getByRole("button", { name: "Run" });
  await expect(run).toBeDisabled();

  await chooseSpots(page);
  await expect(run).toBeEnabled();
  await run.click();
  await expect(chooser).toBeDisabled();
  // All three tries run at real speed, including with software rendering.
  const result = card.getByLabel("Result");
  await expect(result).toContainText(/Done|Failed/, { timeout: 150_000 });
  await expect(result).toContainText("Done 3/3");
  // The run stays to look at again: scrub back, and play on from there.
  const time = card.getByLabel("Run time");
  await time.fill("5");
  await expect(card.getByRole("button", { name: "Play run" })).toBeVisible();
  await card.getByRole("button", { name: "Speed" }).click();
  await card.getByRole("button", { name: "Play run" }).click();
  await expect.poll(async () => Number(await time.inputValue())).toBeGreaterThan(20);
  await card.getByRole("button", { name: "Pause run" }).click();
  if (process.env.ROBOT_SHOT) await page.screenshot({ path: process.env.ROBOT_SHOT });
  expect(errors).toEqual([]);
});

test("no robot card for a place without a physics scene", async ({ page }) => {
  await serve(page, false);
  await page.goto("/scene.html#" + scene.id);
  await openControls(page);
  await expect(page.getByRole("region", { name: "Model agent" })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole("region", { name: "Robot" })).toHaveCount(0);
});

test("a plain scan shows its building, and a robot drives on it", async ({ page }) => {
  test.setTimeout(200_000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await serve(page, true, false);
  await page.goto("/scene.html#" + scene.id);
  await openControls(page);
  const card = page.getByRole("region", { name: "Robot" });
  await expect(card).toBeVisible({ timeout: 20_000 });
  await chooseSpots(page);
  await card.getByRole("button", { name: "Run" }).click();
  const result = card.getByLabel("Result");
  await expect(result).toContainText(/Done|Failed/, { timeout: 150_000 });
  await expect(result).toContainText("Done 3/3");
  if (process.env.ROBOT_SHOT)
    await page.screenshot({ path: process.env.ROBOT_SHOT + ".plain.png" });
  expect(errors).toEqual([]);
});

test("Stretch 3 picks something up and puts it down where it was told to", async ({ page }) => {
  test.setTimeout(150_000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await serve(page, true, true, true);
  await page.goto("/scene.html#" + scene.id);
  await openControls(page);
  const card = page.getByRole("region", { name: "Robot" });
  await expect(card).toBeVisible({ timeout: 20_000 });
  await card.getByRole("combobox", { name: "Robot" }).selectOption("stretch-3");
  await card.getByRole("radio", { name: /Pick up/ }).click();
  await card.getByRole("button", { name: "Start" }).click();
  // The three taps, by place rather than by pixel; the other tests tap the canvas itself.
  const tapped = await page.evaluate(
    async ([object, source]) => {
      const { pickSpot } = (await import(source)) as {
        pickSpot: (at: number[], yaw?: number, object?: string) => boolean;
      };
      pickSpot([-1.5, 0, 1.6]);
      pickSpot([0, 0, 0], 0, "agent:model:floor-that-is-not-loose");
      pickSpot([-0.6, 0.12, 0.9], 0, object);
      return pickSpot([-2.2, 0, 0.8]);
    },
    [loose.id, "/src/scene/simulator/robots.ts"] as const,
  );
  expect(tapped).toBe(true);
  await card.getByRole("button", { name: "Run" }).click();
  await expect(card.getByLabel("Result")).toContainText("Done 3/3", { timeout: 120_000 });
  if (process.env.ROBOT_SHOT) {
    const time = card.getByLabel("Run time");
    const last = Number(await time.getAttribute("max"));
    for (const [k, share] of [0.07, 0.12, 0.16, 0.22, 0.29].entries()) {
      await time.fill(String(Math.round(last * share)));
      await page.waitForTimeout(300);
      await page.screenshot({ path: `${process.env.ROBOT_SHOT}.stretch${String(k)}.png` });
    }
  }
  expect(errors).toEqual([]);
});
