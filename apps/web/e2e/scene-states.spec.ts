import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { captureUX } from "./sceneShots";
import { trackRoomRetries } from "./sceneOffline";

test.use({ viewport: { width: 1440, height: 900 } });

const scene = {
  id: randomUUID(),
  name: "Living room",
  version: 0,
  createdAt: new Date().toISOString(),
};

test("loading and offline states are icons, and a hovered card opens without a second read", async ({
  page,
}) => {
  const expectOffline = await trackRoomRetries(page);
  await page.emulateMedia({ reducedMotion: "reduce" });
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  let list!: () => void;
  const listed = new Promise<void>((resolve) => {
    list = resolve;
  });
  const reads: string[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    reads.push(path);
    if (path.endsWith("/scenes")) {
      await listed;
      return route.fulfill({ json: [scene] });
    }
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], elements: [], events: [] } });
    // No room server: the view retries its join, then offers Reconnect.
    if (path.endsWith("/token")) return route.fulfill({ status: 503, json: {} });
    if (path.endsWith(scene.id)) return route.fulfill({ json: scene });
    return route.fulfill({ json: [] });
  });
  await page.goto("/scene.html");
  // The list's title stays put while skeleton cards stand in for the places.
  await expect(page.getByRole("status", { name: "Loading places" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Places" })).toBeVisible();
  await captureUX(page, "loading-places");
  list();
  const card = page.locator(".scene-cards a");
  await expect(card).toHaveCount(1);
  // No thumbnail: the place icon fills the tile.
  await expect(card.locator(".scene-cover svg")).toBeVisible();
  await card.hover();
  await expect.poll(() => reads.filter((p) => p.endsWith("/snapshot")).length).toBe(1);
  await card.click();
  await expect(page.getByRole("heading", { name: scene.name })).toBeVisible();
  await expect(page.getByRole("status", { name: "Connecting" })).toBeVisible();
  await expectOffline();
  await expect(page.getByLabel("Offline")).toBeVisible();
  await captureUX(page, "place-offline");
  expect(reads.filter((p) => p.endsWith("/snapshot"))).toHaveLength(1);
  expect(errors).toEqual([]);
});
