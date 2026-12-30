import { expect, test, type Page } from "@playwright/test";
import { encode } from "@twin/live";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { randomUUID } from "node:crypto";
import type { components } from "@twin/contracts";
import type { Element } from "../src/scene/store";
import { pick as pickView } from "./sceneViews";

// Screenshots for review: R13_SHOTS=<directory>.
const shots = process.env.R13_SHOTS;
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

async function shot(page: Page, name: string) {
  if (!shots) return;
  mkdirSync(shots, { recursive: true });
  await page.screenshot({ path: resolve(shots, name + ".png") });
}

type Quad = [number[], number[], number[], number[]];
/** One mesh add packet per quad, split n × n. */
function quads(faces: [Quad, number][], n: number, ms: number) {
  const out: Uint8Array[] = [];
  let anchor = 1;
  for (const [[a, b, , d], color] of faces) {
    const values: number[] = [];
    const indices: number[] = [];
    const lerp = (p: number[], q: number[], t: number) =>
      p.map((x, i) => x + ((q[i] ?? 0) - x) * t);
    for (let j = 0; j <= n; j++)
      for (let i = 0; i <= n; i++) {
        const u = lerp(a, b, i / n);
        const v = lerp(a, d, j / n);
        values.push(...u.map((x, k) => x + (v[k] ?? 0) - (a[k] ?? 0)));
      }
    for (let j = 0; j < n; j++)
      for (let i = 0; i < n; i++) {
        const p = j * (n + 1) + i;
        indices.push(p, p + 1, p + n + 1, p + 1, p + n + 2, p + n + 1);
      }
    out.push(encode({ kind: "add", anchor: anchor++, color, ms, values, indices }));
  }
  return Buffer.concat(out);
}

// A 4 × 4 m room, 2.5 m high, with a far wall photo.
const W = 2,
  H = 2.5;
const room: [Quad, number][] = [
  [
    [
      [-W, 0, W],
      [W, 0, W],
      [W, 0, -W],
      [-W, 0, -W],
    ],
    0x8c7a64,
  ],
  [
    [
      [-W, 0, -W],
      [W, 0, -W],
      [W, H, -W],
      [-W, H, -W],
    ],
    0xc9d3de,
  ],
  [
    [
      [-W, 0, W],
      [W, 0, W],
      [W, H, W],
      [-W, H, W],
    ],
    0xb8c4d0,
  ],
  [
    [
      [-W, 0, -W],
      [-W, 0, W],
      [-W, H, W],
      [-W, H, -W],
    ],
    0xa9b6c4,
  ],
  [
    [
      [W, 0, -W],
      [W, 0, W],
      [W, H, W],
      [W, H, -W],
    ],
    0xa9b6c4,
  ],
  [
    [
      [-W, H, -W],
      [W, H, -W],
      [W, H, W],
      [-W, H, W],
    ],
    0xd8dde4,
  ],
];

async function jpeg(page: Page, width: number, height: number) {
  return page.evaluate(
    ([w, h]) => {
      const canvas = document.createElement("canvas");
      canvas.width = w!;
      canvas.height = h!;
      const ctx = canvas.getContext("2d")!;
      ctx.fillStyle = "#f2e6cf";
      ctx.fillRect(0, 0, w!, h!);
      ctx.fillStyle = "#2f6f8f";
      ctx.fillRect(w! * 0.3, h! * 0.2, w! * 0.4, h! * 0.45);
      ctx.fillStyle = "#9a5b2e";
      ctx.fillRect(0, h! * 0.8, w!, h! * 0.2);
      return canvas.toDataURL("image/jpeg").split(",")[1]!;
    },
    [width, height],
  );
}
function t2kf(image: string) {
  const grid = Buffer.alloc(24 + 32 * 24 * 2);
  grid.write("T2KF");
  grid.writeUInt16LE(32, 4);
  grid.writeUInt16LE(24, 6);
  [2, 2, 0.5, 0.5].forEach((v, i) => grid.writeFloatLE(v, 8 + 4 * i));
  for (let i = 24; i < grid.length; i += 2) grid.writeUInt16LE(3900, i);
  return Buffer.concat([grid, Buffer.from(image, "base64")]);
}

const livekit = (sensor: string, tall = false) => `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    callbacks={}
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(key,fn){this.callbacks[key]=fn}
    async connect(){
      const person={identity:"sensor:${sensor}"}
      this.remoteParticipants.set(person.identity,person)
      const frame=document.createElement("canvas")
      frame.width=${tall ? 180 : 320}; frame.height=${tall ? 320 : 180}
      const ctx=frame.getContext("2d")
      // A landscape sensor buffer from a portrait phone: up is to the left.
      ctx.fillStyle="#367d99"; ctx.fillRect(0,0,320,180)
      ctx.fillStyle="#f6d27a"; ctx.fillRect(0,0,60,180)
      ctx.fillStyle="white"; ctx.font="20px sans-serif"; ctx.fillText("Simulated",110,95)
      const stream=frame.captureStream(3)
      setInterval(()=>{ctx.fillStyle="#367d99";ctx.fillRect(300,0,1,1)},300)
      this.callbacks.TrackSubscribed({kind:"video",attach:v=>{v.srcObject=stream},detach:()=>{},getRTCStatsReport:async()=>new Map()},null,person)
      window.addEventListener("fixture",e=>{
        const {topic,data}=e.detail
        this.callbacks.DataReceived(new Uint8Array(data),person,null,topic)
      })
    }
    async disconnect(){}
  }`;

async function place(page: Page, tall = false) {
  const scene = {
    id: randomUUID(),
    name: "Studio",
    createdAt: new Date(Date.now() - 60000).toISOString(),
    version: 5,
  };
  // Three sensors registered by one iPhone over three scans.
  const sensors = ["a", "b", "c"].map((n) => ({
    id: randomUUID(),
    name: "iPhone",
    kind: "phone",
    simulated: true,
    calibration: null,
    n,
  }));
  const live = sensors[1]!.id;
  // The server clock runs two minutes ahead of this laptop.
  const ahead = Date.now() + 120000;
  const element = (version: number, id: string, layer: string, cls: string, pose: number[]) =>
    ({
      id,
      version,
      class: cls,
      layer,
      createdAt: new Date(ahead + version).toISOString(),
      supersededAt: null,
      pose,
      bounds: [-W, 0, -W, W, H, W],
      provenance: "observed",
      evidenceRefs: [live],
    }) satisfies Element;
  const elements = [
    element(1, "kf:" + live + ":1", "photo", "keyframe", [-1, 1.25, 2, 0, 0, 0, 1]),
    element(2, "kf:" + live + ":2", "photo", "keyframe", [1, 1.25, 2, 0, 0, 0, 1]),
    element(3, "mesh:" + live + ":1", "mesh", "chunk", [0, 0, 0, 0, 0, 0, 1]),
    element(4, "mesh:" + live + ":2", "mesh", "chunk", [0, 0, 0, 0, 0, 0, 1]),
    // Committed after the manifest: loads on its own. A table.
    element(5, "mesh:" + live + ":9", "mesh", "chunk", [0, 0, 0, 0, 0, 0, 1]),
  ];
  const table = quads(
    [
      [
        [
          [-0.6, 0.75, 0.4],
          [0.6, 0.75, 0.4],
          [0.6, 0.75, -0.4],
          [-0.6, 0.75, -0.4],
        ],
        0x6b4f3a,
      ],
    ],
    1,
    1,
  );
  const thumb = t2kf(await jpeg(page, 64, 48));
  const full = t2kf(await jpeg(page, 640, 480));
  const requests: string[] = [];
  const calls: string[] = [];
  let deleted = false;
  await page.addInitScript((writeToken) => {
    localStorage.setItem("twin.settings.v1", JSON.stringify({ state: { writeToken }, version: 3 }));
  }, randomUUID());
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({ contentType: "text/javascript", body: livekit(live, tall) }),
  );
  await page.route(/\/api\/v1\/scenes(\?.*)?$/, (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get("deleted") === "true")
      return route.fulfill({
        json: deleted
          ? [
              {
                ...scene,
                deletedAt: new Date().toISOString(),
                restoreUntil: new Date(Date.now() + 7 * 86400000).toISOString(),
              },
            ]
          : [],
      });
    return route.fulfill({ json: deleted ? [] : [scene] });
  });
  await page.route("**/api/v1/scenes/active", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/v1/scenes/*/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (request.method() !== "GET") calls.push(request.method() + " " + path);
    if (path.endsWith("/restore")) {
      deleted = false;
      return route.fulfill({ json: {} });
    }
    if (path.includes("/previews/")) {
      const version = Number(path.split("/").pop());
      const max = url.searchParams.get("max");
      requests.push(String(version) + (max ? "@" + max : ""));
      if (version >= 3)
        return route.fulfill({
          body: version === 5 ? table : Buffer.alloc(0),
          contentType: "application/octet-stream",
        });
      return route.fulfill({ body: max ? thumb : full, contentType: "application/octet-stream" });
    }
    if (path.endsWith("/lod"))
      return route.fulfill({
        json: {
          version: 4,
          mesh: [
            { level: 0, triangles: 12, path: "/lod/mesh/0" },
            { level: 1, triangles: 192, path: "/lod/mesh/1" },
          ],
          photoMax: 256,
        },
      });
    if (path.endsWith("/lod/mesh/0"))
      return route.fulfill({ body: quads(room, 1, 1), contentType: "application/octet-stream" });
    if (path.endsWith("/lod/mesh/1")) {
      // The fine level is slow, so the coarse one must show first.
      await new Promise((r) => setTimeout(r, 2500));
      return route
        .fulfill({ body: quads(room, 4, 1), contentType: "application/octet-stream" })
        .catch(() => undefined);
    }
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors, elements, events: [], scans: [] } });
    if (path.endsWith("/sensors")) return route.fulfill({ json: sensors });
    if (path.endsWith("/thumbnail/0")) return route.fulfill({ status: 404 });
    return route.fulfill({ json: scene });
  });
  await page.route("**/api/v1/scenes/*", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/active")) return route.fulfill({ json: [] });
    if (request.method() === "DELETE") {
      calls.push("DELETE " + path);
      deleted = true;
      return route.fulfill({
        json: {
          deletedAt: new Date().toISOString(),
          restoreUntil: new Date(Date.now() + 7 * 86400000).toISOString(),
        },
      });
    }
    return route.fulfill({ json: scene });
  });
  const send = (topic: string, data: Uint8Array) =>
    page.evaluate((detail) => window.dispatchEvent(new CustomEvent("fixture", { detail })), {
      topic,
      data: Array.from(data),
    });
  return { scene, requests, calls, send };
}

test("a place opens coarse first, with photos, despite a server clock ahead, and again on re-entry", async ({
  page,
}) => {
  const { scene, requests } = await place(page);
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  const opened = Date.now();
  await page.goto("/scene.html#" + scene.id);
  // Coarse mesh before the slow fine level, and thumbnails before any full frame.
  await expect(stage).toHaveAttribute("data-mesh-lod", "1");
  await expect(canvas).toHaveAttribute("data-photo-at", /\d+/);
  const coarseMs = Date.now() - opened;
  await expect(stage).toHaveAttribute("data-keyframes", "2");
  const photos = requests.filter((r) => /^[12](@|$)/.test(r));
  expect(photos.slice(0, 2).sort()).toEqual(["1@256", "2@256"]);
  await expect(stage).toHaveAttribute("data-cutaway", "true");
  await shot(page, "coarse-mesh-photos");
  await expect(stage).toHaveAttribute("data-mesh-lod", "2");
  await pickView(page, "Shape");
  // Full frames replace the thumbnails; the later chunk loads alone.
  await expect
    .poll(() => requests.includes("1") && requests.includes("2") && requests.includes("5"))
    .toBe(true);
  expect(requests).not.toContain("3");
  expect(requests).not.toContain("4");
  await expect(stage).toHaveAttribute("data-mesh", "2");
  test.info().annotations.push({ type: "coarse-ms", description: String(coarseMs) });

  // Leave and re-enter: every persisted revision is back at once.
  await page.locator("header").getByRole("link", { name: "Places" }).click();
  await expect(page.getByRole("heading", { name: "Places" })).toBeVisible();
  await page.goto("/scene.html#" + scene.id);
  await expect(stage).toHaveAttribute("data-mesh-lod", "1");
  await expect(stage).toHaveAttribute("data-keyframes", "2");
  await expect(canvas).toHaveAttribute("data-photo-at", /\d+/);
});

test("cutaway hides the near wall and ceiling, and orbit, pan and zoom move the view", async ({
  page,
}) => {
  const { scene } = await place(page);
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  await page.goto("/scene.html#" + scene.id);
  await expect(stage).toHaveAttribute("data-mesh-lod", "2");
  await pickView(page, "Shape");
  await expect(stage).toHaveAttribute("data-mesh", "2");
  await page.getByRole("button", { name: "Place menu" }).click();
  const button = page.getByRole("switch", { name: "Walls" });
  // Bring the walls back for the whole-room reference.
  await expect(button).not.toBeChecked();
  await button.click();
  await expect(button).toBeChecked();
  await page.keyboard.press("Escape");
  await page.waitForTimeout(300);
  const whole = await canvas.screenshot();
  await shot(page, "cutaway-off");
  await page.getByRole("button", { name: "Place menu" }).click();
  await button.click();
  await page.keyboard.press("Escape");
  await expect(stage).toHaveAttribute("data-cutaway", "true");
  await expect(stage).toHaveAttribute("data-ceiling", "2.50");
  await expect.poll(async () => (await canvas.screenshot()).equals(whole)).toBe(false);
  await shot(page, "cutaway-on");

  const box = (await canvas.boundingBox())!;
  const centre = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  let before = await canvas.screenshot();
  const moved = async () => {
    await expect.poll(async () => (await canvas.screenshot()).equals(before)).toBe(false);
    // Damping: the view keeps easing, then settles.
    await page.waitForTimeout(800);
    before = await canvas.screenshot();
  };
  await page.mouse.move(centre.x, centre.y);
  await page.mouse.down();
  await page.mouse.move(centre.x + 120, centre.y + 30, { steps: 6 });
  await page.mouse.up();
  await moved();
  await page.mouse.move(centre.x, centre.y);
  await page.mouse.down({ button: "right" });
  await page.mouse.move(centre.x - 80, centre.y, { steps: 4 });
  await page.mouse.up({ button: "right" });
  await moved();
  await page.mouse.wheel(0, -300);
  await moved();
  await page.keyboard.press("Home");
});

test("one iPhone is one sensor, and its portrait video stands upright", async ({ page }) => {
  const { scene, send } = await place(page);
  await page.goto("/scene.html#" + scene.id);
  const aside = page.locator(".device-sheet");
  await expect(aside).toHaveAccessibleName("Cameras");
  await expect(aside).toHaveAttribute("data-count", "1");
  await expect(aside.locator("article")).toHaveCount(1);
  await expect(aside.locator("article").getByText("Simulated")).toBeVisible();
  const preview = aside.locator(".preview");
  // The pose can arrive before video metadata makes the preview measurable.
  await expect(preview).toBeVisible();
  await expect(preview).toHaveAttribute("data-rotation", "0");
  const s = Math.SQRT1_2;
  await send("pose", encode({ kind: "pose", ms: Date.now(), values: [0, 1.4, 1.5, 0, 0, -s, s] }));
  await expect(preview).toHaveAttribute("data-rotation", "90");
  await page.locator(".camera-open").click();
  const size = await preview.boundingBox();
  expect(size!.height).toBeGreaterThan(size!.width);
  await shot(page, "sensors-one-phone");
});

test("a phone whose frames carry WebRTC rotation is not turned twice", async ({ page }) => {
  const { scene, send } = await place(page, true);
  await page.goto("/scene.html#" + scene.id);
  const preview = page.locator(".device-sheet .preview");
  await expect
    .poll(() =>
      page.locator(".device-sheet video").evaluate((v) => (v as HTMLVideoElement).videoHeight),
    )
    .toBeGreaterThan(0);
  const s = Math.SQRT1_2;
  await send("pose", encode({ kind: "pose", ms: Date.now(), values: [0, 1.4, 1.5, 0, 0, -s, s] }));
  await expect(preview).toHaveAttribute("data-portrait", "true");
  await expect(preview).toHaveAttribute("data-rotation", "0");
  await page.locator(".camera-open").click();
  const size = await preview.boundingBox();
  expect(size!.height).toBeGreaterThan(size!.width);
});

test("deleting a place asks first, goes to the index, and Undo or Restore bring it back", async ({
  page,
}) => {
  const { scene, calls } = await place(page);
  await page.goto("/scene.html#" + scene.id);
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Delete place" }).click();
  const dialog = page.getByRole("dialog", { name: "Confirm delete" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("heading")).toHaveText("Delete Studio?");
  await shot(page, "delete-confirm");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
  expect(calls.filter((c) => c.startsWith("DELETE"))).toEqual([]);
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Delete place" }).click();
  await dialog.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByRole("heading", { name: "No places" })).toBeVisible();
  expect(calls).toContain("DELETE /api/v1/scenes/" + scene.id);
  const undo = page.getByRole("status").filter({ hasText: "Deleted" });
  await expect(undo).toBeVisible();
  // The restore entry lists the place for seven days.
  await page.locator(".scene-deleted summary").click();
  await expect(page.locator(".scene-deleted")).toContainText("Studio");
  await expect(page.locator(".scene-deleted")).toContainText("7 d");
  await shot(page, "deleted-restore");
  await undo.getByRole("button", { name: "Undo" }).click();
  await expect(page.getByRole("link", { name: /Studio/ })).toBeVisible();
  expect(calls).toContain("POST /api/v1/scenes/" + scene.id + "/restore");
});

test("Model manages a place agent and tolerates missing routes", async ({ page }) => {
  const { scene } = await place(page);
  const mutations: string[] = [];
  let enabled = false;
  const before = { psnr: 17, lpips: 0.21, depthMm: 9 };
  const score = { psnr: 21, lpips: 0.11, depthMm: 4 };
  const model = {
    region: "0,0",
    at: new Date().toISOString(),
    author: "opus",
    reviewer: "astra",
    before,
    score,
    changed: ["desk"],
    removed: [],
  } satisfies Omit<components["schemas"]["ModelVersion"], "version">;
  const versions: components["schemas"]["ModelVersion"][] = [
    { ...model, version: 1, restored: null },
    { ...model, version: 2, restored: null },
  ];
  const tasks: { id: string; text: string; due: string }[] = [];
  let missing = false;
  await page.route(/\/scenes\/[^/]+\/agent(\/.*)?$/, (route) => {
    const req = route.request();
    const path = req.url().split("/agent")[1]!;
    if (missing) return route.fulfill({ status: 404 });
    if (req.method() !== "GET")
      mutations.push(req.method() + " " + path + " " + (req.postData() ?? ""));
    if (path === "/enabled") {
      if (req.method() === "PUT") {
        enabled = (req.postDataJSON() as { enabled: boolean }).enabled;
      }
      return route.fulfill({ json: { enabled } });
    }
    if (path === "/tasks")
      tasks.push({ id: randomUUID(), text: "Desk", due: new Date().toISOString() });
    if (path === "/rollback/1") {
      const version = { ...model, version: 3, restored: 1 };
      versions.push(version);
      return route.fulfill({ json: { version, revisions: [] } });
    }
    return route.fulfill({
      json: {
        agentEnabled: enabled,
        tasks,
        steps: [],
        lease: null,
        completed: {},
        reservedCents: {},
        retryAt: null,
        versions,
      },
    });
  });
  await page.goto("/scene.html#" + scene.id);
  const pick = (name: string) => pickView(page, name);
  await pick("Model");
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Model and robot" }).click();
  const agent = page.getByRole("region", { name: "Model agent" });
  await agent.getByRole("button", { name: "Start" }).click();
  await expect(agent).toContainText("Done");
  await expect(agent).toContainText("17 → 21");
  await agent.getByRole("textbox", { name: "Nudge" }).fill("Desk");
  await agent.getByLabel("Send nudge").click();
  await expect(agent.getByRole("textbox", { name: "Nudge" })).toHaveValue("");
  await agent.getByLabel("Model menu").click();
  await expect(agent.getByRole("switch")).toBeChecked();
  await agent.getByText("Restore v1").click();
  await expect
    .poll(() => mutations)
    .toEqual([
      'PUT /enabled {"enabled":true,"source":"web"}',
      'POST /tasks {"text":"Desk"}',
      "POST /rollback/1 ",
    ]);
  // Finish the post-restore status read before simulating a missing route.
  await expect(agent.getByText("v3", { exact: true })).toBeVisible();
  await pick("Real");
  missing = true;
  const result = page.waitForResponse((response) => response.url().endsWith("/agent"));
  await pick("Model");
  expect((await result).status()).toBe(404);
  await expect(agent).toHaveCount(0);
});
