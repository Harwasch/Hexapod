import { expect, test, type Page } from "@playwright/test";
import { encode } from "@twin/live";
import { randomUUID } from "node:crypto";
import type { Element } from "../src/scene/store";
import type { components } from "@twin/contracts";
import { pick as pickView } from "./sceneViews";

type PlaceScenes = components["schemas"]["PlaceScenes"];
type Placement = components["schemas"]["PlaceSceneRead"]["placement"];

// After-screenshots for the live-clarity review, at twice the CSS pixels.
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, trace: "off" });

async function shot(page: Page, name: string) {
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: test.info().outputPath(name + ".png") });
}

// The room transport only: a worker's `state` delta arrives through a `fixture` event.
const ROOM = `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    callbacks={}
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(key,fn){this.callbacks[key]=fn}
    async connect(){
      window.addEventListener("fixture",e=>{
        this.callbacks.DataReceived(new Uint8Array(e.detail),{identity:"worker:fixture"},null,"state")
      })
    }
    async disconnect(){}
  }`;

test("an approximate scene draws faint in its ring, slides when placed, and is nudged by hand", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const created = new Date(Date.now() - 60_000).toISOString();
  const scene = { id: randomUUID(), name: "Two rooms", createdAt: created, version: 2 };
  const main = { scan: randomUUID(), sensor: randomUUID(), group: randomUUID() };
  const other = { scan: randomUUID(), sensor: randomUUID(), group: randomUUID() };
  const origin = [1.6, 0, 0.6, 0, 0, 0, 1];
  const scan = (id: string, sensorId: string, pose: number[], placement: Placement) => ({
    id,
    sensorId,
    startedAt: created,
    stoppedAt: created,
    captureId: null,
    quality: null,
    buildJobId: null,
    pose,
    result: "ok",
    method: "test",
    residuals: {},
    placement,
  });
  let scenes: PlaceScenes = {
    scenes: [
      {
        sceneGroup: main.group,
        main: true,
        placement: "locked",
        uncertaintyM: null,
        uncertaintyDeg: null,
        scans: [scan(main.scan, main.sensor, [0, 0, 0, 0, 0, 0, 1], "locked")],
      },
      {
        sceneGroup: other.group,
        main: false,
        placement: "approximate",
        uncertaintyM: 1.2,
        uncertaintyDeg: 25,
        scans: [scan(other.scan, other.sensor, origin, "approximate")],
      },
    ],
    links: [],
    batches: [],
  };
  const chunk = (id: string, version: number, pose: number[]): Element => ({
    id,
    version,
    class: "chunk",
    layer: "mesh",
    createdAt: created,
    supersededAt: null,
    pose,
    bounds: [-1, 0, -1, 1, 1, 1],
    provenance: "observed",
    evidenceRefs: [],
  });
  const elements = [
    chunk("mesh:" + main.sensor + ":1", 1, [-1.6, 0, -0.6, 0, 0, 0, 1]),
    chunk("mesh:" + other.sensor + ":1", 2, origin),
  ];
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
  const posted: { path: string; body: unknown }[] = [];
  const reads: string[] = [];
  const moved = (from: number[], to: number[]) => ({
    scanId: other.scan,
    sensorId: other.sensor,
    moved: true,
    elements: 1,
    from: { pose: from, group: other.group, placement: "approximate" },
    to: { pose: to, group: other.group, placement: "hand" },
  });
  let placedAt = origin;
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({ contentType: "text/javascript", body: ROOM }),
  );
  await page.route("**/api/v1/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    reads.push(path);
    const places = "/api/v1/places/" + scene.id;
    if (path === places + "/scenes") return route.fulfill({ json: scenes });
    if (path === places + "/scenes/" + other.group + "/pose") {
      const body = request.postDataJSON() as { x: number; y: number; z: number; yawDeg: number };
      posted.push({ path, body });
      const to = [body.x, body.y, body.z, 0, Math.sin((body.yawDeg * Math.PI) / 360), 0, 1];
      to[6] = Math.cos((body.yawDeg * Math.PI) / 360);
      const reply = { batch: "b1", reason: "nudge", moves: [moved(placedAt, to)], merged: [] };
      placedAt = to;
      placed(to, "hand");
      return route.fulfill({ json: reply });
    }
    if (path === places + "/placements/b1/undo") {
      posted.push({ path, body: request.postData() });
      const reply = { batch: "b2", reason: "undo", moves: [moved(placedAt, origin)], merged: [] };
      placedAt = origin;
      placed(origin, "approximate");
      return route.fulfill({ json: reply });
    }
    if (path.includes("/previews/"))
      return route.fulfill({
        body: quad(path.endsWith("/1") ? 0xa6c6e8 : 0xe8b27a),
        contentType: "application/octet-stream",
      });
    if (path.endsWith("/lod") || path.includes("/agent")) return route.fulfill({ status: 404 });
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], elements, events: [], scans: [] } });
    if (path.endsWith("/sensors")) return route.fulfill({ json: [] });
    if (path.endsWith(scene.id)) return route.fulfill({ json: scene });
    return route.fulfill({ json: [] });
  });
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage");
  // The surfaces show in Shape; Real has no photos in this fixture.
  await pickView(page, "Shape");
  await expect(stage).toHaveAttribute("data-mesh-visible", "true");
  // Both scans' surfaces are drawn; only the approximate one is faint, in one ring.
  await expect(stage).toHaveAttribute("data-mesh", "2");
  await expect(stage).toHaveAttribute("data-place-rings", "1");
  await expect(stage).toHaveAttribute("data-place-faint", "1");
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Scenes", exact: true }).click();
  const chip = page.getByRole("button", { name: "Scene 2" });
  await expect(chip).toHaveAttribute("data-placement", "approximate");
  await shot(page, "approximate");

  // A scene-placed event from the server slides the scene to its new pose.
  const relocated = [2.4, 0, 1.4, 0, 0, 0, 1];
  const sent = reads.length;
  const send = (delta: object) =>
    page.evaluate((delta) => {
      const data = Array.from(new TextEncoder().encode(JSON.stringify(delta)));
      window.dispatchEvent(new CustomEvent("fixture", { detail: data }));
    }, delta);
  const placed = (pose: number[], placement: Placement) => {
    const [, second] = scenes.scenes;
    scenes = {
      ...scenes,
      scenes: [
        scenes.scenes[0]!,
        {
          ...second!,
          placement,
          uncertaintyM: { relocalized: 0.3, hand: 0.25, approximate: 1.2, locked: null }[placement],
          scans: [scan(other.scan, other.sensor, pose, placement)],
        },
      ],
    };
  };
  // The batch's moved rows come first, then its event, as the server commits them.
  placed(relocated, "relocalized");
  await send({
    op: "upsert",
    version: 3,
    ms: Date.now(),
    element: chunk("mesh:" + other.sensor + ":1", 3, relocated),
  });
  placedAt = relocated;
  await send({
    op: "event",
    version: 4,
    ms: Date.now(),
    event: {
      id: randomUUID(),
      version: 4,
      kind: "scene-placed",
      time: new Date().toISOString(),
      elementRefs: [],
      payload: { batch: "b0", reason: "realign", moves: [moved(origin, relocated)], merged: [] },
    },
  });
  // A slide started and landed (state, not frame timing: software GL frames can outlast it).
  await expect(stage).toHaveAttribute("data-place-slides", "1");
  await expect(stage).toHaveAttribute("data-place-moving", "0");
  // Measured now: full strength.
  await expect(stage).toHaveAttribute("data-place-faint", "0");
  await expect(chip).toHaveAttribute("data-placement", "relocalized");
  // ...and reads the scenes again.
  await expect
    .poll(() => reads.slice(sent).filter((p) => p.endsWith("/scenes")).length)
    .toBeGreaterThan(0);

  // Select, drag on the ground and turn, then Done.
  await chip.click();
  await expect(chip).toHaveAttribute("aria-pressed", "true");
  const handle = page.getByRole("button", { name: "Move scene" });
  const turn = page.getByRole("button", { name: "Turn scene" });
  await expect(handle).toBeVisible();
  await expect(turn).toBeVisible();
  await expect(page.getByRole("button", { name: "Done" })).toHaveCount(0);
  // Handles follow the drawn scene on the next frame: read a position once it holds still.
  const settled = async (target: typeof handle) => {
    let last = "";
    await expect
      .poll(async () => {
        const b = await target.boundingBox();
        const now = b ? [b.x, b.y].map(Math.round).join(",") : "";
        const still = now !== "" && now === last;
        last = now;
        return still;
      })
      .toBe(true);
    return (await target.boundingBox())!;
  };
  const original = await settled(handle);
  await handle.press("ArrowRight");
  await expect(page.getByRole("button", { name: "Done" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(handle).toBeHidden();
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Scenes", exact: true }).click();
  await expect(chip).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByRole("button", { name: "Done" })).toHaveCount(0);
  await chip.click();
  const box = await settled(handle);
  expect(box.x).toBeCloseTo(original.x, 0);
  expect(box.y).toBeCloseTo(original.y, 0);
  const before = await settled(turn);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 - 140, box.y + box.height / 2 + 20, { steps: 6 });
  await page.mouse.up();
  // The yaw handle went with the scene; press it where it is now.
  await expect
    .poll(async () => {
      const b = await turn.boundingBox();
      return b ? Math.hypot(b.x - before.x, b.y - before.y) : 0;
    })
    .toBeGreaterThan(40);
  const yaw = await settled(turn);
  // The move drag set a hand pose.
  await expect(turn).toHaveAttribute("data-yaw-deg", /^-?\d+$/);
  const start = Number(await turn.getAttribute("data-yaw-deg"));
  await page.mouse.move(yaw.x + yaw.width / 2, yaw.y + yaw.height / 2);
  await page.mouse.down();
  await page.mouse.move(yaw.x + yaw.width / 2 + 60, yaw.y + yaw.height / 2 - 60, { steps: 6 });
  await page.mouse.up();
  await expect
    .poll(async () => Math.abs(Number(await turn.getAttribute("data-yaw-deg")) - start))
    .toBeGreaterThan(5);
  const done = page.getByRole("button", { name: "Done" });
  await expect(done).toBeVisible();
  await expect(done).toHaveText("");
  await shot(page, "nudge");
  await done.click();
  await expect.poll(() => posted.length).toBe(1);
  // The server then streams the moved row and the batch's own event, which is not slid again.
  const row = (version: number) =>
    send({
      op: "upsert",
      version,
      ms: Date.now(),
      element: chunk("mesh:" + other.sensor + ":1", version, placedAt),
    });
  await row(5);
  const body = posted[0]!.body as Record<string, number | string>;
  expect(Object.keys(body).sort()).toEqual(
    ["mode", "uncertaintyDeg", "uncertaintyM", "x", "y", "yawDeg", "z"].sort(),
  );
  expect(body).toMatchObject({ mode: "set", y: 0, uncertaintyM: 0.25, uncertaintyDeg: 5 });
  // Dragged on the ground away from where the event put it.
  expect(Math.hypot(Number(body.x) - 2.4, Number(body.z) - 1.4)).toBeGreaterThan(0.3);
  expect(Math.abs(Number(body.yawDeg))).toBeGreaterThan(5);
  const undo = page.getByRole("button", { name: "Undo" });
  await expect(undo).toBeVisible();
  await expect(undo).toHaveText("");
  await expect(done).toHaveCount(0);
  await shot(page, "placed");
  await undo.click();
  await expect.poll(() => posted.length).toBe(2);
  await row(6);
  expect(posted[1]!.path).toBe("/api/v1/places/" + scene.id + "/placements/b1/undo");
  await expect(undo).toHaveCount(0);
  await expect(stage).toHaveAttribute("data-place-moving", "0");
  // Approximate again once the scenes are read back: faint.
  await expect(chip).toHaveAttribute("data-placement", "approximate");
  await expect(stage).toHaveAttribute("data-place-faint", "1");
  await shot(page, "undone");
  expect(errors).toEqual([]);
});
