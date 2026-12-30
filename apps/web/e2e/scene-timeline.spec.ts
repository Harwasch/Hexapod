import { expect, test, type Page } from "@playwright/test";
import { encode } from "@twin/live";
import { randomUUID } from "node:crypto";
import type { Element } from "../src/scene/store";
import { seekTo } from "./timelineAxis";

// Moving through a scan's time keeps what was already read: revisited instants, playback and
// Now ask the server for no surface twice. Synthetic scan, mocked API, 60 ms from the server.
test.use({ viewport: { width: 1280, height: 800 }, trace: "off" });

// TIMELINE_CHUNKS=1200 for a bench closer to a whole room's scan.
const CHUNKS = Number(process.env.TIMELINE_CHUNKS ?? 300);
const PHOTOS = 12;
const SCAN_MS = 60_000;
const DELAY_MS = 60;
/** Every piece is remeshed twice after it first appears. */
const REVISIONS = 3;

/** One bumpy wall piece, 20 × 20 cm. */
function piece(k: number, revision: number) {
  const n = 12;
  const values: number[] = [];
  const indices: number[] = [];
  const angle = ((k % 30) / 30) * 2 * Math.PI;
  for (let j = 0; j <= n; j++)
    for (let i = 0; i <= n; i++) {
      const a = angle + (i / n) * 0.21;
      const r = 2 + 0.004 * Math.sin(i * 3 + j * 5 + revision);
      values.push(Math.cos(a) * r, (Math.floor(k / 30) + j / n) * 0.25, Math.sin(a) * r);
    }
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++) {
      const p = j * (n + 1) + i;
      indices.push(p, p + 1, p + n + 1, p + 1, p + n + 2, p + n + 1);
    }
  return Buffer.from(encode({ kind: "add", anchor: k, color: 0, ms: 1, values, indices }));
}

/** A T2KF photo: 32 x 24 depths of 2 m, then a JPEG in one colour per photo. */
async function photo(page: Page, k: number) {
  const image = await page.evaluate((hue) => {
    const canvas = document.createElement("canvas");
    canvas.width = 640;
    canvas.height = 480;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = `hsl(${String(hue)} 60% 55%)`;
    ctx.fillRect(0, 0, 640, 480);
    return canvas.toDataURL("image/jpeg", 0.9).split(",")[1]!;
  }, k * 30);
  const grid = Buffer.alloc(24 + 32 * 24 * 2);
  grid.write("T2KF");
  grid.writeUInt16LE(32, 4);
  grid.writeUInt16LE(24, 6);
  [0.8, 1.07, 0.5, 0.5].forEach((v, i) => grid.writeFloatLE(v, 8 + 4 * i));
  for (let i = 24; i < grid.length; i += 2) grid.writeUInt16LE(2000, i);
  return Buffer.concat([grid, Buffer.from(image, "base64")]);
}

const livekit = `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(){}
    async connect(){}
    async disconnect(){}
  }`;

/** `refused`: a server from before /history and /chunks, whose gate answers this instead. */
async function place(page: Page, refused?: number) {
  const start = Date.now() - 10 * 60_000;
  const iso = (ms: number) => new Date(ms).toISOString();
  const sensor = randomUUID();
  const scanId = randomUUID();
  const scene = {
    id: randomUUID(),
    name: "Studio",
    createdAt: iso(start),
    version: CHUNKS * REVISIONS + PHOTOS + 10,
    scanId,
    stoppedAt: iso(start + SCAN_MS),
    quality: null,
    keepImproving: false,
  };
  const bodies = new Map<number, Buffer>();
  const rows: Element[] = [];
  for (let k = 0; k < CHUNKS; k++)
    for (let revision = 0; revision < REVISIONS; revision++) {
      const version = 1 + rows.length;
      const from = start + (k / CHUNKS) * SCAN_MS * 0.8 + revision * 4000;
      bodies.set(version, piece(k, revision));
      rows.push({
        id: `mesh:${sensor}:${String(k)}`,
        version,
        class: "chunk",
        layer: "mesh",
        createdAt: iso(from),
        supersededAt: revision < REVISIONS - 1 ? iso(from + 4000) : null,
        pose: [0, 0, 0, 0, 0, 0, 1],
        bounds: [-2, 0, -2, 2, 2.5, 2],
        provenance: "observed",
        evidenceRefs: [sensor],
      });
    }
  // The phone turned once around in the middle, one photo every 30 degrees.
  for (let k = 0; k < PHOTOS; k++) {
    const yaw = (k / PHOTOS) * 2 * Math.PI;
    const version = 1 + rows.length;
    bodies.set(version, await photo(page, k));
    rows.push({
      id: `kf:${sensor}:${String(k)}`,
      version,
      class: "keyframe",
      layer: "photo",
      createdAt: iso(start + (k / PHOTOS) * SCAN_MS * 0.8),
      supersededAt: null,
      pose: [0, 1.25, 0, 0, Math.sin(yaw / 2), 0, Math.cos(yaw / 2)],
      bounds: [-2, 0, -2, 2, 2.5, 2],
      provenance: "observed",
      evidenceRefs: [sensor],
    });
  }
  const at = (ms: number) =>
    rows.filter(
      (e) => Date.parse(e.createdAt) <= ms && (!e.supersededAt || Date.parse(e.supersededAt) > ms),
    );
  const scans = [
    {
      id: scanId,
      sensorId: sensor,
      startedAt: iso(start),
      stoppedAt: iso(start + SCAN_MS),
      quality: null,
      method: "phone",
      pose: [0, 0, 0, 0, 0, 0, 1],
      residuals: {},
      result: "ok",
      captureId: null,
      buildJobId: null,
    },
  ];
  const traffic = { requests: 0, bytes: 0, chunks: [] as number[], photos: [] as string[] };
  await page.addInitScript((writeToken) => {
    localStorage["twin.settings.v1"] ??= JSON.stringify({ state: { writeToken }, version: 3 });
  }, randomUUID());
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({ contentType: "text/javascript", body: livekit }),
  );
  await page.route(/\/api\/v1\/scenes(\?.*)?$/, (route) => route.fulfill({ json: [scene] }));
  await page.route("**/api/v1/scenes/*", (route) =>
    route.fulfill({ json: route.request().url().endsWith("/active") ? [] : scene }),
  );
  await page.route("**/api/v1/scenes/*/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    await new Promise((r) => setTimeout(r, DELAY_MS));
    const send = (body: Buffer, contentType = "application/octet-stream") => {
      traffic.requests++;
      traffic.bytes += body.length;
      return route.fulfill({ body, contentType }).catch(() => undefined);
    };
    const json = (data: unknown) => send(Buffer.from(JSON.stringify(data)), "application/json");
    if (refused && /\/(history|chunks)$/.test(path))
      return route.fulfill({ status: refused, json: {} });
    if (path.includes("/previews/")) {
      const version = Number(path.split("/").pop());
      if (version > CHUNKS * REVISIONS)
        traffic.photos.push(String(version) + (url.search || "?full"));
      else traffic.chunks.push(version);
      return send(bodies.get(version) ?? Buffer.alloc(8));
    }
    if (path.endsWith("/chunks")) {
      const versions = url.searchParams.getAll("versions").map(Number);
      traffic.chunks.push(...versions);
      return send(
        Buffer.concat(
          versions.flatMap((version) => {
            const body = bodies.get(version) ?? Buffer.alloc(0);
            const head = Buffer.alloc(8);
            head.writeUInt32LE(version, 0);
            head.writeUInt32LE(body.length, 4);
            return [head, body];
          }),
        ),
      );
    }
    if (path.endsWith("/history"))
      return json({ start: null, end: iso(Date.now()), sensors: [], elements: rows });
    if (path.endsWith("/snapshot")) {
      const then = url.searchParams.get("at");
      return json({
        scene,
        sensors: [],
        elements: then ? at(Date.parse(then)) : at(Date.now()),
        events: [],
        scans,
      });
    }
    if (path.endsWith("/activity"))
      return json({
        spans: [{ start: iso(start), end: iso(start + SCAN_MS) }],
        lastChangeAt: null,
      });
    if (path.endsWith("/token")) return json({});
    if (path.endsWith("/sensors")) return json([]);
    return route.fulfill({ status: 404, json: {} });
  });
  return { scene, start, at, traffic };
}

test.setTimeout(120_000);
test("moving through time reads each surface once, and Now is there at once", async ({ page }) => {
  const { scene, start, at, traffic } = await place(page);
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage");
  await expect(stage).toHaveAttribute("data-mesh", String(CHUNKS), { timeout: 60_000 });

  const report: Record<string, object> = {};
  /** Do something, wait for `count` pieces on screen, and note what it took. */
  async function step(name: string, act: () => Promise<unknown>, count: () => number) {
    const before = { ...traffic, chunks: traffic.chunks.length, photos: traffic.photos.length };
    const began = Date.now();
    await act();
    await page.waitForFunction(
      (n) => document.querySelector<HTMLElement>(".stage")?.dataset.mesh === String(n),
      count(),
      { polling: "raf", timeout: 30_000 },
    );
    const ms = Date.now() - began;
    // Then until the photos on it stop changing.
    const photos = await page.evaluate(async () => {
      const canvas = document.querySelector<HTMLElement>(".stage canvas")!;
      const read = () =>
        String(canvas.dataset.realTextured) + "/" + String(canvas.dataset.realFull);
      const began = performance.now();
      let last = read();
      let changed = began;
      while (performance.now() - changed < 700) {
        await new Promise(requestAnimationFrame);
        if (read() !== last) {
          last = read();
          changed = performance.now();
        }
      }
      return { ms: Math.round(changed - began), textured: last };
    });
    const used = {
      ms,
      photosMs: ms + photos.ms,
      textured: photos.textured,
      requests: traffic.requests - before.requests,
      kB: Math.round((traffic.bytes - before.bytes) / 1000),
      chunks: traffic.chunks.length - before.chunks,
      photos: traffic.photos.length - before.photos,
    };
    report[name] = used;
    return used;
  }
  const pieces = (ms: number) => at(ms).filter((e) => e.layer === "mesh").length;
  const early = start + 0.3 * SCAN_MS;
  const late = start + 0.7 * SCAN_MS;
  const now = page.getByRole("button", { name: "Now", exact: true });

  await step(
    "first seek",
    () => seekTo(page, early),
    () => pieces(early),
  );
  await step(
    "seek on",
    () => seekTo(page, late),
    () => pieces(late),
  );
  await step(
    "seek back",
    () => seekTo(page, early),
    () => pieces(early),
  );
  const latest = await step(
    "Now",
    () => now.click(),
    () => CHUNKS,
  );
  await expect(stage).toHaveAttribute("data-at", "now");
  await expect(now).toHaveCount(0);
  const again = await step(
    "seek after Now",
    () => seekTo(page, early),
    () => pieces(early),
  );
  // Playing: how far the 3D is behind the clock, sampled every frame.
  const before = { ...traffic, chunks: traffic.chunks.length, photos: traffic.photos.length };
  await page.getByRole("button", { name: "Play", exact: true }).click();
  const seen = await page.evaluate(async () => {
    const el = document.querySelector<HTMLElement>(".stage")!;
    const out: [number, number][] = [];
    const end = performance.now() + 5000;
    while (performance.now() < end) {
      await new Promise(requestAnimationFrame);
      out.push([Number(el.dataset.at), Number(el.dataset.mesh)]);
    }
    return out;
  });
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  const shown = seen.map(([ms, count]) => count / Math.max(1, pieces(ms)));
  report["play 5 s"] = {
    frames: seen.length,
    steps: new Set(seen.map(([ms]) => ms)).size,
    shownPercent: Math.round((100 * shown.reduce((a, b) => a + b, 0)) / shown.length),
    requests: traffic.requests - before.requests,
    kB: Math.round((traffic.bytes - before.bytes) / 1000),
    chunks: traffic.chunks.length - before.chunks,
    photos: traffic.photos.length - before.photos,
  };
  console.info("Timeline", JSON.stringify(report));
  for (const used of [latest, again]) expect([used.chunks, used.photos]).toEqual([0, 0]);
  // Whole stretches at a time, not a request for each piece.
  expect(traffic.requests).toBeLessThan(CHUNKS / 4);
  // Nothing was read twice, playing included.
  expect(new Set(traffic.chunks).size).toBe(traffic.chunks.length);
  expect(new Set(traffic.photos).size).toBe(traffic.photos.length);
});

test("the place menu turns on Blender navigation: buttons, keys and trackpad", async ({ page }) => {
  const { scene } = await place(page);
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  await expect(stage).toHaveAttribute("data-mesh", String(CHUNKS), { timeout: 60_000 });
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("switch", { name: "Expert" }).click();
  await page.getByRole("button", { name: "Blender", exact: true }).click();
  if (process.env.TIMELINE_SHOTS) {
    await page.waitForTimeout(400);
    await page.screenshot({ path: process.env.TIMELINE_SHOTS + "/menu.png" });
  }
  await page.keyboard.press("Escape");
  const dock = page.getByRole("group", { name: "Expert", exact: true });
  await expect(dock).toBeHidden();
  const box = (await canvas.boundingBox())!;
  const middle = { x: box.x + box.width / 2, y: box.y + box.height / 3 };
  /** The picture, once it has come to rest. */
  const rest = async () => {
    let last = await canvas.screenshot();
    for (;;) {
      await page.waitForTimeout(300);
      const next = await canvas.screenshot();
      if (next.equals(last)) return next;
      last = next;
    }
  };
  const seen = [await rest()];
  const changed = async () => {
    const next = await rest();
    expect(seen.some((before) => before.equals(next))).toBe(false);
    seen.push(next);
  };
  await page.mouse.move(middle.x, middle.y);
  await page.mouse.down({ button: "middle" });
  await page.mouse.move(middle.x + 80, middle.y + 20, { steps: 4 });
  await page.mouse.up({ button: "middle" });
  await changed();
  await page.keyboard.press("Digit7");
  await changed();
  if (process.env.TIMELINE_SHOTS)
    await page.screenshot({ path: process.env.TIMELINE_SHOTS + "/top.png" });
  await page.keyboard.press("Numpad1");
  await changed();
  await page.mouse.wheel(3, 7);
  await changed();
  // Escape turned Expert off. Navigation is a separate browser preference.
  await page.reload();
  await page.getByRole("button", { name: "Place menu" }).click();
  const expert = page.getByRole("switch", { name: "Expert" });
  await expect(expert).not.toBeChecked();
  await expert.click();
  await expect(dock.getByRole("button", { name: "Blender", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

for (const refused of [401, 403, 404])
  test(`an older server that answers ${String(refused)} still shows now and the past`, async ({
    page,
  }) => {
    const { scene, start, at } = await place(page, refused);
    await page.goto("/scene.html#" + scene.id);
    const stage = page.locator(".stage");
    await expect(stage).toHaveAttribute("data-mesh", String(CHUNKS), { timeout: 60_000 });
    const early = start + 0.3 * SCAN_MS;
    await seekTo(page, early);
    const count = at(early).filter((e) => e.layer === "mesh").length;
    await expect(stage).toHaveAttribute("data-mesh", String(count), { timeout: 30_000 });
    await page.getByRole("button", { name: "Now", exact: true }).click();
    await expect(stage).toHaveAttribute("data-mesh", String(CHUNKS));
  });
