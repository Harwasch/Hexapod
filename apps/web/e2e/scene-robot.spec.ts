import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";

/**
 * The Simulator's robot card: pick a robot, tap a start and a goal on the model, Run, and read
 * the result. Mocked API with the robot thread's synthetic room as the place's physics scene.
 */
const room: unknown = JSON.parse(
  readFileSync(
    new URL("../src/scene/simulator/physics/fixtures/room.json", import.meta.url),
    "utf8",
  ),
);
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

async function serve(page: Page, physics: boolean, modelled = true) {
  let asked = 0;
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/snapshot"))
      return route.fulfill({
        json: { scene, sensors: [], elements: modelled ? [floor] : [], events: [] },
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
          : route.fulfill({ json: room });
    if (path.endsWith("/token")) return route.fulfill({ status: 503, json: {} });
    if (path.endsWith(scene.id)) return route.fulfill({ json: scene });
    return route.fulfill({ json: [] });
  });
}

test("a robot drives to a tapped goal and reports how it went", async ({ page }) => {
  test.setTimeout(200_000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await serve(page, true);
  await page.goto("/scene.html#" + scene.id);
  await page.locator("nav[aria-label=View]").getByRole("button", { name: "Simulator" }).click();
  const card = page.getByRole("region", { name: "Robot" });
  await expect(card).toBeVisible({ timeout: 20_000 });
  await expect(card.getByText("Simulated")).toBeVisible();
  await expect(card.getByRole("radio", { name: /Pick up/ })).toBeDisabled();
  const run = card.getByRole("button", { name: "Run" });
  await expect(run).toBeDisabled();

  const canvas = page.locator("canvas").first();
  const box = await canvas.boundingBox();
  if (!box) throw Error("no canvas");
  await card.getByRole("button", { name: "Start" }).click();
  await page.mouse.click(box.x + box.width * 0.45, box.y + box.height * 0.6);
  await expect(card.getByRole("button", { name: "Goal" })).toHaveAttribute("aria-pressed", "true");
  await page.mouse.click(box.x + box.width * 0.55, box.y + box.height * 0.55);
  await expect(run).toBeEnabled();
  await run.click();
  // Three tries at real speed are 38 s at best, and 72 s measured with five browsers drawing in
  // software on four cores.
  const result = card.getByLabel("Result");
  await expect(result).toContainText(/Done|Failed/, { timeout: 150_000 });
  await expect(result).toContainText(/\d\/3/);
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
  await page.locator("nav[aria-label=View]").getByRole("button", { name: "Simulator" }).click();
  await expect(page.getByRole("region", { name: "Model agent" })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole("region", { name: "Robot" })).toHaveCount(0);
});

test("a plain scan shows its building, and a robot drives on it", async ({ page }) => {
  test.setTimeout(200_000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await serve(page, true, false);
  await page.goto("/scene.html#" + scene.id);
  await page.locator("nav[aria-label=View]").getByRole("button", { name: "Simulator" }).click();
  const card = page.getByRole("region", { name: "Robot" });
  await expect(card).toBeVisible({ timeout: 20_000 });
  const canvas = page.locator("canvas").first();
  const box = await canvas.boundingBox();
  if (!box) throw Error("no canvas");
  await card.getByRole("button", { name: "Start" }).click();
  await page.mouse.click(box.x + box.width * 0.45, box.y + box.height * 0.6);
  await expect(card.getByRole("button", { name: "Goal" })).toHaveAttribute("aria-pressed", "true");
  await page.mouse.click(box.x + box.width * 0.55, box.y + box.height * 0.55);
  await card.getByRole("button", { name: "Run" }).click();
  await expect(card.getByLabel("Result")).toContainText(/\d\/3/, { timeout: 150_000 });
  if (process.env.ROBOT_SHOT)
    await page.screenshot({ path: process.env.ROBOT_SHOT + ".plain.png" });
  expect(errors).toEqual([]);
});
