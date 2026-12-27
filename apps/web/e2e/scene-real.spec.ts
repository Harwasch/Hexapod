import { expect, test, type Page } from "@playwright/test";
import { encode } from "@twin/live";
import { randomUUID } from "node:crypto";
import type { Element, Snapshot } from "../src/scene/store";
import { glb } from "../src/scene/layers/glbFixture";

// The Real view: the LiDAR mesh textured with the phone's photos while live, then the
// build's textured mesh (contracts.md §5 mesh-lod) in its place. Synthetic room, mocked API.
// REAL_SHOTS=<directory> also saves review screenshots of the swap.
const shots = process.env.REAL_SHOTS;
test.use({
  viewport: { width: 1280, height: 800 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});
const shot = async (page: Page, name: string) => {
  if (shots) await page.screenshot({ path: `${shots}/after-${name}.png` });
};

type Quad = [number[], number[], number[], number[]];
function quad([a, b, , d]: Quad, n: number, anchor: number) {
  const values: number[] = [];
  const indices: number[] = [];
  for (let j = 0; j <= n; j++)
    for (let i = 0; i <= n; i++)
      for (let k = 0; k < 3; k++)
        values.push(
          (a[k] ?? 0) +
            ((b[k] ?? 0) - (a[k] ?? 0)) * (i / n) +
            ((d[k] ?? 0) - (a[k] ?? 0)) * (j / n),
        );
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++) {
      const p = j * (n + 1) + i;
      indices.push(p, p + 1, p + n + 1, p + 1, p + n + 2, p + n + 1);
    }
  return {
    values,
    indices,
    packet: Buffer.from(encode({ kind: "add", anchor, color: 0, ms: 1, values, indices })),
  };
}
const W = 2,
  H = 2.5;
const far: Quad = [
  [-W, 0, -W],
  [W, 0, -W],
  [W, H, -W],
  [-W, H, -W],
];
const floor: Quad = [
  [-W, 0, W],
  [W, 0, W],
  [W, 0, -W],
  [-W, 0, -W],
];

/** A JPEG of the photo the phone took: a blue panel on a cream wall, or one flat colour. */
async function jpeg(page: Page, width: number, height: number, flat?: string) {
  return Buffer.from(
    await page.evaluate(
      ([w, h, colour]) => {
        const canvas = document.createElement("canvas");
        canvas.width = w as number;
        canvas.height = h as number;
        const ctx = canvas.getContext("2d")!;
        ctx.fillStyle = (colour as string) || "#f2e6cf";
        ctx.fillRect(0, 0, w as number, h as number);
        if (!colour) {
          ctx.fillStyle = "#1f5fbf";
          ctx.fillRect(
            (w as number) * 0.2,
            (h as number) * 0.2,
            (w as number) * 0.6,
            (h as number) * 0.5,
          );
        }
        return canvas.toDataURL("image/jpeg", 0.9).split(",")[1]!;
      },
      [width, height, flat ?? ""],
    ),
    "base64",
  );
}
/** T2KF: 32 × 24 depth at 3.5 m (the far wall), 4:3 camera, then the JPEG. */
function t2kf(image: Buffer) {
  const grid = Buffer.alloc(24 + 32 * 24 * 2);
  grid.write("T2KF");
  grid.writeUInt16LE(32, 4);
  grid.writeUInt16LE(24, 6);
  [0.6, 0.8, 0.5, 0.5].forEach((v, i) => grid.writeFloatLE(v, 8 + 4 * i));
  for (let i = 24; i < grid.length; i += 2) grid.writeUInt16LE(3500, i);
  return Buffer.concat([grid, image]);
}

const livekit = `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    callbacks={}
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(key,fn){this.callbacks[key]=fn}
    async connect(){
      const worker={identity:"worker:buildup"}
      window.addEventListener("publish",({detail:{id,stream}})=>{
        const person={identity:"sensor:"+id,sid:id}
        this.remoteParticipants.set(person.identity,person)
        this.callbacks.TrackSubscribed({
          kind:"video",
          attach(v){ v.srcObject=stream },
          detach(v){ if(v) v.srcObject=null },
          async getRTCStatsReport(){return [{type:"inbound-rtp",kind:"video",framesDecoded:Date.now(),bytesReceived:0}]}
        },{},person)
        const send=(topic,obj)=>this.callbacks.DataReceived(new TextEncoder().encode(JSON.stringify(obj)), person,null,topic)
        send("budget",{fixed:true,level:"Watch",simulated:true})
        window.addEventListener("capture",()=>send("frame",{ms:Date.now()}))
      })
      window.addEventListener("fixture",e=>{
        const {topic,data}=e.detail
        this.callbacks.DataReceived(new Uint8Array(data),worker,null,topic)
      })
    }
    async disconnect(){}
  }`;

async function place(page: Page, sensors: Snapshot["sensors"] = []) {
  const scene = {
    id: randomUUID(),
    name: "Studio",
    createdAt: new Date(Date.now() - 60000).toISOString(),
    version: 5,
  };
  const sensor = randomUUID();
  const at = Date.now() - 30000;
  const element = (version: number, id: string, layer: string, cls: string, extra: object = {}) =>
    ({
      id,
      version,
      class: cls,
      layer,
      createdAt: new Date(at + version).toISOString(),
      supersededAt: null,
      pose: [0, 0, 0, 0, 0, 0, 1],
      bounds: [-W, 0, -W, W, H, W],
      provenance: "observed",
      evidenceRefs: [sensor],
      ...extra,
    }) as Element;
  const elements = [
    element(1, "kf:" + sensor + ":1", "photo", "keyframe", { pose: [0, 1.25, 1.5, 0, 0, 0, 1] }),
    element(2, "mesh:" + sensor + ":1", "mesh", "chunk"),
    element(3, "mesh:" + sensor + ":2", "mesh", "chunk"),
    // A splat tile from the buildup worker: Real never draws or reads it.
    element(4, "spz:" + sensor + ":1", "photo", "spz", { evidenceRefs: ["kf:" + sensor + ":1"] }),
  ];
  if (sensors.length) elements.push(element(5, "mesh:" + sensor + ":3", "mesh", "chunk"));
  const blocker = quad(
    [
      [0.72, 1.36, 0],
      [0.88, 1.36, 0],
      [0.88, 1.56, 0],
      [0.72, 1.56, 0],
    ],
    1,
    3,
  );
  const full = t2kf(await jpeg(page, 640, 480));
  const thumb = t2kf(await jpeg(page, 160, 120));
  const wall = quad(far, 6, 1);
  const ground = quad(floor, 6, 2);
  // The build: one coarse level (the far wall, green), then two finer tiles (red).
  const uv = (values: number[]) =>
    values.flatMap((_, i) =>
      i % 3 === 0 ? [(values[i]! + W) / (2 * W), 1 - (values[i + 1] ?? 0) / H] : [],
    );
  const coarse = glb(wall.values, wall.indices, {
    uvs: uv(wall.values),
    jpeg: await jpeg(page, 64, 64, "#2a9d3a"),
  });
  const red = await jpeg(page, 64, 64, "#c0392b");
  const half = (left: boolean) => {
    const q: Quad = left
      ? [far[0], [0, 0, -W], [0, H, -W], far[3]]
      : [[0, 0, -W], far[1], far[2], [0, H, -W]];
    const m = quad(q, 4, 9);
    return glb(m.values, m.indices, { uvs: uv(m.values), jpeg: red });
  };
  const tiles: Record<string, ArrayBuffer> = { "0": coarse, "1a": half(true), "1b": half(false) };
  const requests: string[] = [];
  await page.addInitScript((writeToken) => {
    localStorage.setItem("twin.settings.v1", JSON.stringify({ state: { writeToken }, version: 3 }));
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
    const build = /\/builds\/b\/(\w+)\.glb$/.exec(path)?.[1];
    if (build) {
      requests.push("glb:" + build);
      // Finer tiles stream in slowly, so the coarse level must carry the view first.
      if (build !== "0") await new Promise((r) => setTimeout(r, 1500));
      return route
        .fulfill({ body: Buffer.from(tiles[build]!), contentType: "model/gltf-binary" })
        .catch(() => undefined);
    }
    if (path.includes("/previews/")) {
      const version = Number(path.split("/").pop());
      const max = url.searchParams.get("max");
      requests.push(String(version) + (max ? "@" + max : ""));
      const body =
        version === 1
          ? max
            ? thumb
            : full
          : version === 2
            ? wall.packet
            : version === 3
              ? ground.packet
              : version === 5
                ? blocker.packet
                : Buffer.alloc(8);
      return route.fulfill({ body, contentType: "application/octet-stream" });
    }
    if (path.endsWith("/lod"))
      return route.fulfill({ json: { version: 0, mesh: [], photoMax: 160 } });
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors, elements, events: [], scans: [] } });
    if (path.endsWith("/sensors")) return route.fulfill({ json: sensors });
    if (path.endsWith("/thumbnail/0")) return route.fulfill({ status: 404 });
    return route.fulfill({ json: scene });
  });
  let version = scene.version;
  const delta = (e: Element) =>
    page.evaluate((detail) => window.dispatchEvent(new CustomEvent("fixture", { detail })), {
      topic: "state",
      data: Array.from(
        Buffer.from(
          JSON.stringify({
            version: ++version,
            ms: Date.now(),
            effectiveAt: e.createdAt,
            op: "upsert",
            element: e,
          }),
        ),
      ),
    });
  const build = (lod: number, tile: string, bounds: number[]) =>
    delta(
      element(10 + Object.keys(tiles).indexOf(tile), "mesh-lod:b:" + tile, "real", "mesh-lod", {
        createdAt: new Date().toISOString(),
        bounds,
        lod,
        url: "/builds/b/" + tile + ".glb",
      }),
    );
  return { scene, requests, build };
}

/** Share of canvas pixels near `rgb` (each channel within 40). */
async function share(page: Page, rgb: [number, number, number]) {
  const png = (await page.locator(".stage canvas").screenshot()).toString("base64");
  return page.evaluate(
    async ([data, [r, g, b]]) => {
      const bitmap = await createImageBitmap(
        await (await fetch("data:image/png;base64," + data)).blob(),
      );
      const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
      const ctx = canvas.getContext("2d")!;
      ctx.drawImage(bitmap, 0, 0);
      const px = ctx.getImageData(0, 0, bitmap.width, bitmap.height).data;
      let hits = 0;
      for (let i = 0; i < px.length; i += 4)
        if (
          Math.abs(px[i]! - r) < 40 &&
          Math.abs(px[i + 1]! - g) < 40 &&
          Math.abs(px[i + 2]! - b) < 40
        )
          hits++;
      return hits / (px.length / 4);
    },
    [png, rgb] as const,
  );
}

async function inside(page: Page) {
  await page.evaluate(() =>
    (
      window as unknown as { sceneBench: { look: (e: number[], t: number[]) => void } }
    ).sceneBench.look([0, 1.25, 1.9], [0, 1.25, -2]),
  );
}

test("Real textures the live LiDAR mesh with the phone's photo, sharpened, never a splat", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const { scene, requests } = await place(page);
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  await expect(page.getByRole("button", { name: "Scan", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(stage).toHaveAttribute("data-cutaway", "false");
  await expect(stage).toHaveAttribute("data-mesh", "2");
  await expect(canvas).toHaveAttribute("data-real-textured", /^[1-9]/);
  await expect(canvas).toHaveAttribute("data-photo-at", /\d+/);
  // Thumbnail first, then the full frame, without waiting for anything else.
  await expect(canvas).toHaveAttribute("data-real-full", "1");
  expect(requests.indexOf("1@160")).toBeLessThan(requests.indexOf("1"));
  await inside(page);
  // The photo's blue panel is on the far wall.
  await expect.poll(() => share(page, [0x1f, 0x5f, 0xbf])).toBeGreaterThan(0.05);
  expect(requests).not.toContain("4");
  expect(Number((await canvas.getAttribute("data-splats")) ?? 0)).toBe(0);
  expect(errors).toEqual([]);
});

test("the built textured mesh replaces the live one in place: coarse first, then finer tiles", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const { scene, requests, build } = await place(page);
  await page.goto("/scene.html#" + scene.id);
  const canvas = page.locator(".stage canvas");
  await expect(canvas).toHaveAttribute("data-real-textured", /^[1-9]/);
  await inside(page);
  await expect.poll(() => share(page, [0x1f, 0x5f, 0xbf])).toBeGreaterThan(0.05);
  await shot(page, "meshlod-0-live-textured");
  // Record every (live, lod) state the canvas goes through from here.
  await page.evaluate(() => {
    const c = document.querySelector<HTMLCanvasElement>(".stage canvas")!;
    const seen: string[] = [];
    (window as unknown as { seen: string[] }).seen = seen;
    new MutationObserver(() =>
      seen.push(`${c.dataset.realLive ?? ""}|${c.dataset.realLod ?? ""}`),
    ).observe(c, { attributes: true });
  });
  await build(0, "0", [-W, 0, -W - 0.01, W, H, -W + 0.01]);
  await build(1, "1a", [-W, 0, -W - 0.01, 0, H, -W + 0.01]);
  await build(1, "1b", [0, 0, -W - 0.01, W, H, -W + 0.01]);
  await expect(canvas).toHaveAttribute("data-real-live", "false");
  await expect(canvas).toHaveAttribute("data-real-lod", "0");
  await expect.poll(() => share(page, [0x2a, 0x9d, 0x3a])).toBeGreaterThan(0.05);
  await shot(page, "meshlod-1-coarse");
  await expect(canvas).toHaveAttribute("data-real-lod", "1", { timeout: 15000 });
  await expect.poll(() => share(page, [0xc0, 0x39, 0x2b])).toBeGreaterThan(0.05);
  await shot(page, "meshlod-2-fine");
  expect(requests.find((r) => r.startsWith("glb:"))).toBe("glb:0");
  // The live mesh went only once the coarse level drew: never a frame with neither.
  const seen = await page.evaluate(() => (window as unknown as { seen: string[] }).seen);
  expect(seen.filter((s) => s.startsWith("false|") && !/\d/.test(s.slice(6)))).toEqual([]);
  expect(errors).toEqual([]);
});

/** Sample the far wall in the straight-on "inside" view, in metres. */
async function wallPattern(page: Page) {
  const png = (await page.locator(".stage canvas").screenshot()).toString("base64");
  return page.evaluate(async (data) => {
    const bitmap = await createImageBitmap(
      await (await fetch("data:image/png;base64," + data)).blob(),
    );
    const ctx = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d")!;
    ctx.drawImage(bitmap, 0, 0);
    const scale = bitmap.height / (2 * 3.9 * Math.tan((22 * Math.PI) / 180));
    function pixel(x: number, y: number) {
      const [r, g, b] = ctx.getImageData(
        bitmap.width / 2 + x * scale,
        bitmap.height / 2 + (1.25 - y) * scale,
        1,
        1,
      ).data;
      if (g! > 200 && r! < 50 && b! < 50) return "green";
      if (r! > 200 && b! > 200 && g! < 50) return "magenta";
      if (b! > 135 && b! > r! + 70 && b! > g! + 40) return "scan";
      return "other";
    }
    return [pixel(-0.5, 1.75), pixel(1.6, 0.75), pixel(0.4, 1.75), pixel(-1.5, 1.75)];
  }, png);
}

test("a Simulated placed camera colours only the wall it sees and fades when video stalls", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (msg) => {
    if (msg.text().includes("Shader Error")) errors.push(msg.text());
  });
  const id = randomUUID();
  const { scene } = await place(page, [
    {
      id,
      kind: "tapo",
      bridge: true,
      simulated: true,
      name: "Test camera",
      calibration: {
        version: 1,
        createdAt: new Date().toISOString(),
        method: "manual",
        quality: 1,
        registration: "registered",
        pose: [1.1, 1.25, 1.5, 0, 0, 0, 1],
        resolution: [640, 360],
        intrinsics: [640, 640, 319.5, 179.5],
        distortion: [-0.5, 0.18],
      },
    },
  ]);
  await page.goto("/scene.html#" + scene.id);
  await expect(page.locator(".stage")).toHaveAttribute("data-mesh", "3");
  await inside(page);
  await expect(page.locator('[data-sensor="Test camera"]')).toContainText("Simulated");
  await page.evaluate((id) => {
    const source = document.createElement("canvas");
    source.width = 640;
    source.height = 360;
    const ctx = source.getContext("2d")!;
    const stream = source.captureStream(0);
    window.dispatchEvent(new CustomEvent("publish", { detail: { id, stream } }));
    const timer = setInterval(() => {
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, 640, 360);
      // Left boundary at u=.07. The top-left sample is outside the patch
      // with a pinhole lens and inside with this barrel distortion.
      ctx.fillStyle = "#00ff00";
      ctx.fillRect(45, 0, 275, 180);
      ctx.fillStyle = "#ff00ff";
      ctx.fillRect(320, 180, 320, 180);
      (stream.getVideoTracks()[0] as CanvasCaptureMediaStreamTrack).requestFrame();
    }, 80);
    // Sender heartbeats alone must never keep a frozen video alive.
    setInterval(() => window.dispatchEvent(new Event("capture")), 80);
    window.addEventListener("stall", () => clearInterval(timer), { once: true });
  }, id);
  // The small blocker casts a shadow on (0.4,1.75) from the camera, but
  // leaves that point visible to the viewer. The last point is outside the lens.
  await expect.poll(() => wallPattern(page)).toEqual(["green", "magenta", "scan", "scan"]);
  await page.evaluate(() => window.dispatchEvent(new Event("stall")));
  await expect
    .poll(() => wallPattern(page), { timeout: 5000 })
    .toEqual(["scan", "scan", "scan", "scan"]);
  expect(errors).toEqual([]);
});
