import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { hasOffice, office } from "./officeFixture";
import type { Element } from "../src/scene/store";

// Review screenshots, not a check: REAL_SHOTS=<directory> REAL_TAG=before|after. Uses the
// read-only Office copy (officeFixture.ts); skipped in the normal suite.
const shots = process.env.REAL_SHOTS;
const tag = process.env.REAL_TAG ?? "after";
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, trace: "off" });

const livekit = `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    callbacks={}
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(key,fn){this.callbacks[key]=fn}
    async connect(){
      const worker={identity:"worker:buildup"}
      window.addEventListener("fixture",e=>{
        const {topic,data}=e.detail
        this.callbacks.DataReceived(new Uint8Array(data),worker,null,topic)
      })
    }
    async disconnect(){}
  }`;

/** The same view for before and after (sceneBench, dev builds only). */
async function look(page: Page, eye: number[], target: number[]) {
  await page.waitForTimeout(2000);
  await page.evaluate(
    ([e, t]) =>
      (
        window as unknown as { sceneBench: { look: (e: number[], t: number[]) => void } }
      ).sceneBench.look(e!, t!),
    [eye, target],
  );
  await page.waitForTimeout(1500);
}
const centre = [0.4, 0.5, 2.0];
const overview = [2.6, 2.3, 4.6];

async function shot(page: Page, name: string) {
  mkdirSync(shots!, { recursive: true });
  await page.screenshot({ path: resolve(shots!, `${tag}-${name}.png`) });
}

/** Serve the Office with `initial` rows; `delta` pushes one more row as the worker would. */
async function serve(page: Page, initial: Element[], options: { lod?: boolean; slow?: number }) {
  const { scene, elements, previews } = office();
  let version = scene.version;
  const chunks = elements.filter((e) => e.layer === "mesh");
  const covered = Math.max(...chunks.map((e) => e.version));
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({ contentType: "text/javascript", body: livekit }),
  );
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const preview = /\/previews\/(\d+)$/.exec(path)?.[1];
    if (preview) {
      const body = previews.get(Number(preview) % 100000);
      const mesh = chunks.some((e) => e.version === Number(preview) % 100000);
      if (mesh && options.slow) await new Promise((r) => setTimeout(r, options.slow));
      return body
        ? route.fulfill({ body, contentType: "application/octet-stream" }).catch(() => undefined)
        : route.fulfill({ status: 404, json: {} });
    }
    if (path.endsWith("/lod"))
      return options.lod
        ? route.fulfill({
            json: {
              version: covered,
              mesh: [{ level: 0, triangles: 0, path: "/lod/mesh/0" }],
              photoMax: 320,
            },
          })
        : route.fulfill({ status: 404, json: {} });
    if (path.endsWith("/lod/mesh/0"))
      return route.fulfill({
        body: Buffer.concat(chunks.map((e) => previews.get(e.version)!)),
        contentType: "application/octet-stream",
      });
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], elements: initial, events: [] } });
    if (path.endsWith("/sensors")) return route.fulfill({ json: [] });
    if (path.endsWith("/live/wake")) return route.fulfill({ json: {} });
    return route.fulfill({ json: scene });
  });
  const delta = (element: Element) =>
    page.evaluate((detail) => window.dispatchEvent(new CustomEvent("fixture", { detail })), {
      topic: "state",
      data: Array.from(
        Buffer.from(
          JSON.stringify({
            version: ++version,
            ms: Date.parse(element.createdAt),
            effectiveAt: element.createdAt,
            op: "upsert",
            element,
          }),
        ),
      ),
    });
  return { scene, elements, delta };
}

test("shots: live Real view sharpness after a photo arrives", async ({ page }) => {
  test.skip(!shots || !hasOffice(), "Set REAL_SHOTS and keep the Office copy");
  test.setTimeout(180000);
  const { elements } = office();
  const photos = elements
    .filter((e) => e.class === "keyframe")
    .sort((a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt));
  const arrival = photos[Math.floor(photos.length * 0.6)]!;
  const t0 = Date.parse(arrival.createdAt);
  const before = elements.filter((e) => e.layer === "mesh" || Date.parse(e.createdAt) < t0);
  const later = elements
    .filter((e) => e.layer === "photo" && Date.parse(e.createdAt) >= t0)
    .sort((a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt));
  const { scene, delta } = await serve(page, before, {});
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage");
  await expect(stage).toHaveAttribute("data-mesh", /^[1-9]/, { timeout: 60000 });
  // From behind the camera that took the arriving photo, at what it saw.
  const b = arrival.bounds;
  const target = [0, 1, 2].map((i) => ((b[i] ?? 0) + (b[i + 3] ?? 0)) / 2);
  const eye = target.map((t, i) => t + ((arrival.pose[i] ?? 0) - t) * 1.6);
  await look(page, eye, target);
  await page.waitForTimeout(15000);
  // Replay the rest of the scan at its recorded pace from the chosen photo on.
  const start = Date.now();
  const replay = (async () => {
    for (const e of later) {
      const wait = Date.parse(e.createdAt) - t0 - (Date.now() - start);
      if (wait > 0) await page.waitForTimeout(wait);
      await delta(e);
    }
  })();
  await page.waitForTimeout(1000);
  await shot(page, "live-1s");
  await page.waitForTimeout(9000);
  await shot(page, "live-10s");
  await replay;
  // The same view in Shape: which surfaces the LiDAR mesh has there.
  await page.getByRole("button", { name: "Shape", exact: true }).click();
  await page.waitForTimeout(1500);
  await shot(page, "live-shape");
});

test("shots: mesh after a mid-scan join while chunks revise", async ({ page }) => {
  test.skip(!shots || !hasOffice(), "Set REAL_SHOTS and keep the Office copy");
  test.setTimeout(180000);
  const { elements } = office();
  const { scene, delta } = await serve(page, elements, { lod: true, slow: 1500 });
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage");
  await page.getByRole("button", { name: "Shape", exact: true }).click();
  await expect(stage).toHaveAttribute("data-mesh-lod", "1", { timeout: 60000 });
  await look(page, overview, centre);
  await shot(page, "join-mesh-open");
  // One covered chunk revises, as chunks do about every 2 s while a phone scans.
  const chunk = elements.find((e) => e.layer === "mesh")!;
  await delta({
    ...chunk,
    version: chunk.version + 100000,
    createdAt: new Date().toISOString(),
  });
  await page.waitForTimeout(600);
  await shot(page, "join-mesh-revised");
});

test("shots: the place after the build", async ({ page }) => {
  test.skip(!shots || !hasOffice(), "Set REAL_SHOTS and keep the Office copy");
  test.setTimeout(180000);
  const { elements } = office();
  const { scene } = await serve(page, elements, {});
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage");
  await expect(stage).toHaveAttribute("data-mesh", /^[1-9]/, { timeout: 60000 });
  await look(page, overview, centre);
  await page.waitForTimeout(30000);
  await shot(page, "final");
});
