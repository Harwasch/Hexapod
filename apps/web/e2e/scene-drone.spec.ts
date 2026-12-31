import { expect, test } from "@playwright/test";
import { place } from "./clarityFixture";
import { plan } from "../src/scene/drone/plan.fixture";

for (const width of [390, 1440]) {
  test(`DRONE_SCANS off preserves the cab8a80df room and picker at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    const { state, sensor } = await place(page, { track: true });
    const requests: string[] = [];
    page.on("request", (r) => {
      if (/\/(drone|mission)(?:[/?]|$)/.test(new URL(r.url()).pathname)) requests.push(r.url());
    });
    // A subsequent roster can still contain a device registered before the flag went off.
    let roster = false;
    await page.route("**/api/v1/scenes/*/sensors", async (route) => {
      roster = true;
      await route.fulfill({
        json: [sensor, { id: "old", kind: "drone", simulated: true, name: "Neo 2" }],
      });
    });
    await page.goto("/scene.html#" + state.scene.id);
    await expect.poll(() => roster).toBe(true);
    await expect(page.getByRole("heading", { name: "Studio" })).toBeVisible();
    await expect(page.locator(".camera-list article")).toHaveCount(1);
    await expect(page.locator(".room-controls button")).toHaveText(
      width === 390 ? ["Cameras", "Scan", "Simulate"] : ["Live", "Simulate"],
    );
    await page.getByRole("button", { name: "Scan", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Add device" });
    await expect(dialog.locator(".segments button")).toHaveText(["Phone", "Camera"]);
    await dialog.getByRole("button", { name: "Camera", exact: true }).click();
    await expect(dialog).toMatchAriaSnapshot(`
      - dialog "Add device":
        - button "Phone"
        - button "Camera" [pressed]
        - button "Close"
        - button "Pair Tapo"
    `);
    await expect(page.getByText(/Drone|Neo 2/i)).toHaveCount(0);
    await expect(page.locator("[data-signal], .mission-areas, .mission-question")).toHaveCount(0);
    expect(requests).toEqual([]);
  });
}

test("the desktop add sheet stays anchored through outline confirmation", async ({ page }) => {
  const { state, sensor, scans } = await place(page);
  const sensors = [{ ...sensor, kind: "drone", name: "Neo 2" }];
  const snapshot = {
    scene: state.scene,
    sensors,
    scans: scans.slice(-1),
    elements: [],
    events: [],
    droneScans: true,
  };
  await page.route("**/scenes/*/snapshot", (route) => route.fulfill({ json: snapshot }));
  await page.route("**/scenes/*/sensors", (route) => route.fulfill({ json: sensors }));
  await page.route("**/scenes/*/drone/**", (route) =>
    route.fulfill({ json: { now: new Date().toISOString(), stopped: false, frames: [] } }),
  );
  const review = { ...plan };
  await page.route("**/scenes/*/mission", (route) => {
    review.revision = "two";
    return route.fulfill({ json: review.shown });
  });
  await page.route("**/scenes/*/mission/*/outline", (route) => {
    if (route.request().method() === "POST") review.reviewed = true;
    return route.fulfill({ json: review });
  });
  await page.goto("/scene.html#" + state.scene.id);
  await page.getByRole("button", { name: "Scan", exact: true }).click();
  const sheet = page.getByRole("dialog", { name: "Add device" });
  const position = () =>
    sheet.evaluate((el) => {
      const { x, y } = el.getBoundingClientRect();
      return [x, y];
    });
  const start = await position();
  await sheet.getByRole("button", { name: "Drone" }).click();
  const pick = sheet.getByRole("button", { name: /Neo 2/ });
  await expect(pick).toBeVisible();
  expect(await position()).toEqual(start);
  await pick.click();
  await sheet.getByLabel("What to scan").fill("Scan the lounge");
  expect(await position()).toEqual(start);
  await sheet.getByText("Review outline").click();
  await expect(sheet.getByText("±4 cm")).toBeVisible();
  expect(await position()).toEqual(start);
  expect(review.reviewed).toBe(false);
  await sheet.getByText("Confirm outline").click();
  await expect(sheet.getByText("Confirmed")).toBeVisible();
  expect(await position()).toEqual(start);
});
