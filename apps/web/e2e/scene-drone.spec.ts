import { expect, test } from "@playwright/test";
import { place } from "./clarityFixture";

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
