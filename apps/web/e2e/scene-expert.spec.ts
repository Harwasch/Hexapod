import { expect, test } from "@playwright/test";
import { expectSceneSelect } from "./sceneSelect";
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
  await page.keyboard.press("c");
  await expect(page.locator(".add-device:visible")).toHaveCount(1);
  await expect(dock.getByRole("button", { name: "Door camera" })).toContainText("Offline");
  await expect(dock.getByRole("button", { name: "Door camera" })).toContainText(
    "Simulated · Offline",
  );
  await page.keyboard.press("n");
  const rule = dock.getByRole("textbox", { name: "Tell me every time" });
  await rule.fill("Door");
  await rule.press("e");
  await expect(rule).toHaveValue("Doore");
  await rule.press("Escape");
  await expect(rule).toBeFocused();
  await rule.blur();
  await page.keyboard.press("a");
  const scan = dock.getByRole("combobox", { name: "Scan date" });
  await expect(page.getByRole("button", { name: "Show scan" }).locator("svg")).toBeVisible();
  await expectSceneSelect(scan);
  await scan.selectOption(scans[0]!.id);
  await expect(stage).toHaveAttribute("data-at", String(Date.parse(scans[0]!.stoppedAt)));
  await expect(scan.locator("option:checked")).toHaveText(/, \d\d:\d\d$/);
  await expect(dock.getByRole("button", { name: "Delete scan" })).toBeVisible();
  await dock.getByRole("button", { name: "Move scan" }).click();
  await expect(dock.getByLabel("Destination")).toBeVisible();
  await expectSceneSelect(dock.getByLabel("Destination"));
  await dock.getByRole("button", { name: "Cancel" }).click();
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
  const all = dock.getByRole("button", { name: "Cameras", exact: true });
  await expect(all).toHaveText("All cameras");
  await all.click();
  await expect(page.getByRole("dialog", { name: "Cameras" })).toBeVisible();
  await expect(dock).toHaveCount(0);
});

test("Flat keeps the selected view until orbit, and Measure picks the depth grid", async ({
  page,
}) => {
  const { scene } = await days(page);
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage"),
    canvas = stage.locator("canvas");
  await expect(canvas).toHaveAttribute("data-real-textured", /^[1-9]/);
  await page.keyboard.press("e");
  const dock = page.locator(".expert");
  const opacity = dock.getByLabel("Real opacity");
  await opacity.fill("45");
  await expect(dock.getByLabel("Mesh opacity")).toHaveValue("100");
  await opacity.dblclick();
  await expect(opacity).toHaveValue("100");
  await dock.getByText("Flat", { exact: true }).click();
  await expect(stage).toHaveAttribute("data-projection", "flat");
  for (const axis of ["Top", "Side", "Front"]) {
    const button = dock.getByRole("button", { name: axis, exact: true });
    await button.click();
    await expect(button).toHaveAttribute("aria-pressed", "true");
  }
  await canvas.press("ArrowRight");
  await expect(dock.getByText("Front", { exact: true })).toHaveAttribute("aria-pressed", "false");
  // The fixture's first camera looks down -Z at a 2 m depth grid.
  await page.evaluate(() => {
    const { sceneBench } = window as unknown as {
      sceneBench: { look: (eye: number[], target: number[]) => void };
    };
    sceneBench.look([0, 1.2, 0], [0, 1.2, -2]);
  });
  await page.keyboard.press("m");
  await dock.getByText("Distance", { exact: true }).first().click();
  await canvas.press("Enter");
  await canvas.press("ArrowRight");
  await canvas.press("Enter");
  await expect(dock.locator('output[aria-label="Distance"]')).toHaveText(/\d\.\d\d m/);
  await dock.getByRole("button", { name: "ft", exact: true }).click();
  const value = stage.locator(".measure-overlay .surface-label");
  await expect(value).toHaveText(/ft$/);
  await expect(value).toHaveCSS("background-color", /0[.]6\)$/);
  await dock.getByText("Undo", { exact: true }).click();
  await expect(stage.locator("circle")).toHaveCount(1);
  await dock.getByText("Clear", { exact: true }).click();
  await expect(stage.locator("circle")).toHaveCount(0);
  await page.keyboard.press("e");
  await expect(stage).toHaveAttribute("data-projection", "perspective");
});

test("Compare reuses one history read, moves both marks and restores the previous instant", async ({
  page,
}) => {
  const { scene, scans } = await days(page);
  let reads = 0;
  page.on("request", (r) => {
    if (r.url().includes("/history?")) reads++;
  });
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage"),
    canvas = stage.locator("canvas");
  await expect(page.locator(".line-dock")).toBeVisible();
  await page.keyboard.press("e");
  await page.keyboard.press("a");
  const scan = page.getByLabel("Scan date");
  await expect(page.getByRole("button", { name: "Show scan" }).locator("svg")).toBeVisible();
  await scan.selectOption(scans[1]!.id);
  const at = String(Date.parse(scans[1]!.stoppedAt));
  await expect(stage).toHaveAttribute("data-at", at);
  await scan.blur();
  await page.keyboard.press("t");
  const toggle = page.getByRole("switch", { name: "Compare" });
  await toggle.click();
  await expect(canvas).toHaveAttribute("data-compare", "ready");
  await expect(page.locator(".compare-pin")).toHaveCount(2);
  const labels = page.locator(".date-labels .surface-label");
  await expect(labels).toHaveCount(2);
  for (const label of await labels.all())
    await expect(label).toHaveCSS("background-color", /0[.]6\)$/);
  const handle = page.getByRole("slider", { name: "Compare dates" });
  await handle.press("ArrowLeft");
  await expect(page.getByLabel("Split", { exact: true })).toHaveValue("49");
  await page.getByLabel("Split", { exact: true }).fill("20");
  await expect(handle).toHaveValue("20");
  await expectSceneSelect(page.getByLabel("Left date"));
  await expectSceneSelect(page.getByLabel("Right date"));
  await page.getByLabel("Left date").selectOption(at);
  await page.getByLabel("Right date").selectOption(String(Date.parse(scans[0]!.stoppedAt)));
  await expect(canvas).toHaveAttribute("data-compare", "ready");
  expect(reads).toBe(1);
  await toggle.click();
  await expect(page.locator(".compare-pin")).toHaveCount(0);
  await expect(stage).toHaveAttribute("data-at", at);
  await expect(handle).toHaveCount(0);
  await toggle.click();
  await expect(canvas).toHaveAttribute("data-compare", "ready");
  await page.locator(".room-controls").getByText("Simulate").click();
  await expect(handle).toHaveCount(0);
  await expect(canvas).not.toHaveAttribute("data-compare", /.+/);
  await expect(page.locator(".compare-pin")).toHaveCount(0);
  await expect(toggle).toHaveCount(0);
  const live = page.locator(".return-place");
  const dockBottom = await page
    .locator(".expert")
    .evaluate((node) => node.getBoundingClientRect().bottom);
  expect((await live.boundingBox())!.y).toBeGreaterThanOrEqual(dockBottom);
  await live.click();
  await expect(toggle).not.toBeChecked();
});

test("the four metre square fits beside the dock on a portrait tablet", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 1180 });
  const { scene } = await days(page);
  await page.goto("/scene.html#" + scene.id);
  await expect(page.locator(".line-dock")).toBeVisible();
  await page.keyboard.press("e");
  await page.getByRole("switch", { name: "Scale", exact: true }).click();
  // The fixture is 4 m by 4 m. Its diagonal must fit across the remaining stage.
  await expect
    .poll(async () => {
      const pixels = await page.locator(".stage").evaluate((n) => n.clientWidth);
      const scale = await page.locator(".scale").evaluate((n) => ({
        label: n.textContent ?? "",
        width: n.querySelector("span")?.offsetWidth ?? n.clientWidth,
      }));
      return (
        (pixels / scale.width) * parseFloat(scale.label) * (scale.label.includes("cm") ? 0.01 : 1)
      );
    })
    .toBeGreaterThanOrEqual(Math.hypot(4, 4));
});

test("turning Expert off restores the normal layers without losing the selected view", async ({
  page,
}) => {
  const { scene } = await days(page);
  await page.goto("/scene.html#" + scene.id);
  await expect(page.locator(".line-dock")).toBeVisible();
  await page.keyboard.press("e");
  const dock = page.locator(".expert");
  const stage = page.locator(".stage");
  for (const name of ["Real", "Live", "Mesh", "Camera path"])
    await dock.getByRole("switch", { name, exact: true }).click();
  await expect(stage).toHaveAttribute("data-photo-visible", "false");
  await expect(stage).toHaveAttribute("data-live-visible", "false");
  await dock.getByRole("button", { name: "Close Expert" }).click();
  await expect(dock).toBeHidden();
  for (const layer of ["photo", "live", "mesh", "cameras", "agent-model"])
    await expect(stage).toHaveAttribute(
      "data-" + layer + "-visible",
      String(["photo", "live"].includes(layer)),
    );
  await page.keyboard.press("e");
  await expect(dock.getByRole("switch", { name: "Real", exact: true })).toBeChecked();
  await page.keyboard.press("e");
  await page.getByRole("button", { name: "Simulate", exact: true }).click();
  await page.keyboard.press("e");
  await dock.getByRole("button", { name: "Close Expert" }).click();
  await expect(stage).toHaveAttribute("data-agent-model-visible", "true");
});

test("the desktop Expert dock returns after a menu, camera or timeline closes", async ({
  page,
}) => {
  const { scene } = await days(page);
  await page.goto("/scene.html#" + scene.id);
  await expect(page.locator(".line-dock")).toBeVisible();
  await page.keyboard.press("e");
  const dock = page.locator(".expert");
  const menu = page.getByRole("button", { name: "Place menu" });
  await expect(dock).toBeVisible();
  await menu.click();
  await expect(dock).toBeHidden();
  await page.keyboard.press("Escape");
  await expect(dock).toBeVisible();
  await expect(menu).toBeFocused();
  const camera = page.locator(".camera-open").first();
  await camera.click();
  await expect(dock).toBeHidden();
  await page.getByRole("button", { name: "Close panel" }).click();
  await expect(dock).toBeVisible();
  await expect(camera).toBeFocused();
  await page.getByRole("button", { name: "Expand timeline" }).click();
  await expect(dock).toBeHidden();
  await page.getByRole("button", { name: "Shrink timeline" }).click();
  await expect(dock).toBeVisible();
  await expect(page.getByRole("button", { name: "Expand timeline" })).toBeFocused();
  await dock.getByRole("button", { name: "Close Expert" }).click();
  await expect(dock).toBeHidden();
  await menu.click();
  await expect(page.getByRole("switch", { name: "Expert" })).not.toBeChecked();
});

test("View labels share the same left edge and colour", async ({ page }) => {
  const { scene } = await days(page);
  await page.goto("/scene.html#" + scene.id);
  await expect(page.locator(".line-dock")).toBeVisible();
  await page.keyboard.press("e");
  const root = page.locator(".expert .tool-body");
  const real = root.getByRole("switch", { name: "Real", exact: true });
  await expect(real).toBeVisible();
  const projection = root.locator(".tool-read").filter({ hasText: "Projection" });
  const nav = root.locator(".navigation-choice span");
  await expect(nav).toBeVisible();
  for (const label of [real, nav]) {
    await expect(label).toHaveCSS(
      "color",
      await projection.evaluate((el) => getComputedStyle(el).color),
    );
    expect((await label.boundingBox())!.x).toBeCloseTo((await projection.boundingBox())!.x, 0);
  }
});

test("without an agent neither Expert nor its shortcuts open an empty model panel", async ({
  page,
}) => {
  const { scene } = await days(page);
  await page.route("**/agent", (route) => route.fulfill({ status: 404, json: {} }));
  await page.goto("/scene.html#" + scene.id);
  await page.locator(".room-controls").getByText("Simulate").click();
  await expect(page.locator(".model-tools:empty")).toBeAttached();
  await page.keyboard.press("e");
  const dock = page.locator(".expert");
  await expect(dock).toBeVisible();
  for (const key of ["b", "r"]) {
    await page.keyboard.press(key);
    await expect(dock.locator('[data-tool="View"] > button')).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  }
  await expect(dock.locator('[data-tool="Model"], [data-tool="Robot"]')).toBeHidden();
});
