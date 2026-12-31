import { expect, test, type Page } from "@playwright/test";
import { encode } from "@twin/live";
import { randomUUID } from "node:crypto";
import { pick as pickView } from "./sceneViews";

test.use({ viewport: { width: 1440, height: 900 }, trace: "off" });

// Yesterday's two scans line up. Today's stands where the compass guessed: over them, turned.
async function open(page: Page) {
  const id = randomUUID();
  const hour = 3600_000;
  const ago = (hours: number) => new Date(Date.now() - hours * hour).toISOString();
  const group = { old: randomUUID(), today: randomUUID() };
  const loose = [0.4, 0, 0.3, 0, 0.45, 0, 0.89];
  const list = [
    { hours: 27, group: group.old, pose: [-1, 0, 0, 0, 0, 0, 1], placement: "locked" },
    { hours: 26, group: group.old, pose: [1, 0, 0, 0, 0, 0, 1], placement: "locked" },
    { hours: 1, group: group.today, pose: loose, placement: "approximate" },
  ].map((s) => ({ ...s, id: randomUUID(), sensorId: randomUUID() }));
  const scans = list.map((s) => ({
    id: s.id,
    sensorId: s.sensorId,
    startedAt: ago(s.hours),
    stoppedAt: ago(s.hours - 0.5),
    captureId: null,
    quality: null,
    buildJobId: null,
    pose: s.pose,
    result: "ok",
    method: "test",
    residuals: {},
    sceneGroup: s.group,
    placement: s.placement,
    uncertaintyM: s.placement === "locked" ? null : 14.7,
    uncertaintyDeg: s.placement === "locked" ? null : 25,
  }));
  const elements = list.map((s, i) => ({
    id: `mesh:${s.sensorId}:1`,
    version: i + 1,
    class: "chunk",
    layer: "mesh",
    createdAt: ago(s.hours),
    supersededAt: null,
    pose: s.pose,
    bounds: [-1, 0, -1, 1, 1, 1],
    provenance: "observed",
    evidenceRefs: [],
  }));
  const scene = { id, name: "LR1", createdAt: ago(28), version: 3 };
  const scenes = [group.old, group.today].map((key) => {
    const members = scans.filter((s) => s.sceneGroup === key);
    const { placement, uncertaintyM, uncertaintyDeg } = members[0]!;
    const main = key === group.old;
    return { sceneGroup: key, main, placement, uncertaintyM, uncertaintyDeg, scans: members };
  });
  const quad = (color: number) =>
    Buffer.from(
      encode({
        kind: "add",
        anchor: 1,
        color,
        ms: 1,
        values: [-0.8, 0, -0.8, 0.8, 0, -0.8, 0.8, 0, 0.8, -0.8, 0, 0.8, 0, 1.2, 0],
        indices: [0, 1, 2, 0, 2, 3, 0, 1, 4, 1, 2, 4],
      }),
    );
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
        export class Room{remoteParticipants=new Map();localParticipant={publishData:async()=>{}}
        on(){} async connect(){} async disconnect(){}}`,
    }),
  );
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === `/api/v1/places/${id}/scenes`)
      return route.fulfill({ json: { scenes, links: [], batches: [] } });
    if (path.includes("/previews/"))
      return route.fulfill({
        body: quad(path.endsWith("/3") ? 0xe8b27a : 0xa6c6e8),
        contentType: "application/octet-stream",
      });
    if (path.endsWith("/lod") || path.includes("/agent")) return route.fulfill({ status: 404 });
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], elements, events: [], scans } });
    if (path.endsWith(id)) return route.fulfill({ json: scene });
    return route.fulfill({ json: [] });
  });
  await page.goto("/scene.html#" + id);
  await pickView(page, "Shape");
}

test("a scan that has not lined up is drawn by itself, the others one tap away", async ({
  page,
}) => {
  await open(page);
  const stage = page.locator(".stage");
  const choices = page.getByRole("group", { name: "Scans" }).getByRole("button");
  const [place, today] = [choices.first(), choices.last()];
  const shot = (name: string) => page.screenshot({ path: test.info().outputPath(name + ".png") });
  // Today's scan, alone and at full strength.
  await expect(choices).toHaveCount(2);
  await expect(today).toHaveAttribute("aria-pressed", "true");
  await expect(stage).toHaveAttribute("data-mesh", "1");
  await expect(stage).toHaveAttribute("data-place-rings", "0");
  await expect(stage).toHaveAttribute("data-place-faint", "0");
  await shot("today");

  await place.click();
  await expect(place).toHaveAttribute("aria-pressed", "true");
  await expect(stage).toHaveAttribute("data-mesh", "2");
  await expect(page.getByRole("button", { name: "Line up" })).toHaveCount(0);
  await shot("place");

  // By hand, it is laid over the place, faint, with its handles, until that is put away.
  await today.click();
  const line = page.getByRole("button", { name: "Line up" });
  await line.click();
  await expect(stage).toHaveAttribute("data-mesh", "3");
  await expect(stage).toHaveAttribute("data-place-faint", "1");
  await expect(page.getByRole("button", { name: "Move scene" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Turn scene" })).toBeInViewport();
  await shot("line-up");
  await line.click();
  await expect(stage).toHaveAttribute("data-mesh", "1");
  await expect(page.getByRole("button", { name: "Move scene" })).toBeHidden();
});

test("it fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  const choices = page.getByRole("group", { name: "Scans" });
  await expect(choices).toBeVisible();
  const box = (await choices.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  await page.screenshot({ path: test.info().outputPath("phone.png") });
});
