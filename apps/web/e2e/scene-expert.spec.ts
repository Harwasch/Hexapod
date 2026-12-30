import { expect, test } from "@playwright/test";
import { days } from "./lineFixture";

test("Expert shares the stage, alerts and scan history, and keys leave input alone", async ({
  page,
}) => {
  const { scene, scans } = await days(page, { alerts: true });
  await page.goto("/scene.html#" + scene.id);
  await expect(page.locator(".line-dock")).toBeVisible();
  const dock = page.getByRole("group", { name: "Expert", exact: true });
  await expect(dock).toHaveCount(0);
  await page.keyboard.press("e");
  const stage = page.locator(".stage");
  const box = await dock.boundingBox();
  expect(box!.width + box!.x).toBe(page.viewportSize()!.width);
  expect((await stage.boundingBox())!.width).toBeLessThanOrEqual(box!.x);
  for (const [label, id] of [
    ["Mesh", "mesh"],
    ["Camera path", "cameras"],
    ["Real", "photo"],
  ] as const) {
    const toggle = dock.getByRole("switch", { name: label, exact: true });
    await toggle.click();
    await expect(stage).toHaveAttribute("data-" + id + "-visible", String(label !== "Real"));
    await toggle.click();
    await expect(stage).toHaveAttribute("data-" + id + "-visible", String(label === "Real"));
  }
  await page.keyboard.press("n");
  const rule = dock.getByRole("textbox", { name: "Tell me every time" });
  await rule.fill("Door");
  await rule.press("e");
  await expect(rule).toHaveValue("Doore");
  await rule.blur();
  await page.keyboard.press("a");
  const scan = dock.getByRole("combobox", { name: "Scan date" });
  await scan.selectOption(scans[0]!.id);
  await expect(stage).toHaveAttribute("data-at", String(Date.parse(scans[0]!.stoppedAt)));
  await expect(dock.getByRole("button", { name: "Scan options" })).toBeVisible();
  await scan.blur();
  await page.keyboard.press("t");
  await dock.getByRole("button", { name: "Now" }).click();
  await expect(stage).toHaveAttribute("data-at", "now");
  await page.keyboard.press("v");
  await expect(dock.getByRole("switch", { name: "Walls" })).not.toBeChecked();
  await page.keyboard.press("e");
  await expect(dock).toHaveCount(0);
  await page.reload();
  await expect(page.locator(".line-dock")).toBeVisible();
  await expect(dock).toHaveCount(0);
});

test("Expert on a phone grows and shrinks, one section at a time", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 640 });
  const { scene } = await days(page);
  await page.goto("/scene.html#" + scene.id);
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("switch", { name: "Expert" }).click();
  const dock = page.locator(".expert");
  await dock.evaluate(async (node) => {
    await Promise.all(node.getAnimations().map((animation) => animation.finished));
  });
  const half = await dock.boundingBox();
  expect(half!.y).toBeGreaterThan(250);
  await dock.getByRole("button", { name: "Full height" }).click();
  expect((await dock.boundingBox())!.y).toBe(0);
  await dock.getByRole("button", { name: "Camera", exact: true }).click();
  await expect(dock.locator(".tool-name[aria-expanded=true]")).toHaveCount(1);
  await expect(dock.getByRole("switch", { name: "Walls" })).toHaveCount(0);
  await dock.getByRole("button", { name: "Half height" }).click();
  await expect.poll(() => dock.boundingBox()).toEqual(half);
  await dock.getByRole("button", { name: "Cameras", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Cameras" })).toBeVisible();
  await expect(dock).toHaveCount(0);
});
