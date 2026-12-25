import { expect, test } from "@playwright/test";
import { appendFileSync } from "node:fs";
import { encode } from "@twin/live";
import { hasOffice, office } from "./officeFixture";

// A measurement, not a check (REAL_BENCH=<file> appends one JSON line): the Office place in
// the default Real view with a phone streaming poses at 30 Hz. Pose lag is the stage's own
// sample (packet received to frame submitted, as scene-live's SCENE_BENCH reads it); frame
// time is rAF intervals during the pose stream, then during a 10 s orbit.
const out = process.env.REAL_BENCH;
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, trace: "off" });

const livekit = (sensor: string) => `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    callbacks={}
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(key,fn){this.callbacks[key]=fn}
    async connect(){
      const phone={identity:"sensor:${sensor}",attributes:{}}
      this.remoteParticipants.set(phone.identity,phone)
      window.addEventListener("fixture",e=>{
        const {topic,data}=e.detail
        this.callbacks.DataReceived(new Uint8Array(data),phone,null,topic)
      })
    }
    async disconnect(){}
  }`;

const stats = (values: number[]) => {
  const sorted = values.toSorted((a, b) => a - b);
  const at = (q: number) =>
    sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? null;
  return { n: sorted.length, p50: at(0.5), p95: at(0.95), max: sorted.at(-1) ?? null };
};

test("bench: Real view pose lag and frame time on the Office place", async ({ page }) => {
  test.skip(!out, "Set REAL_BENCH");
  test.skip(!hasOffice(), "Needs the Office prod copy");
  test.setTimeout(240000);
  const { scene, elements, previews } = office();
  const sensor = "045246d7-0965-4a2f-a877-0c33764a0907";
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({ contentType: "text/javascript", body: livekit(sensor) }),
  );
  const roster = [
    { id: sensor, name: "iPhone", kind: "phone", simulated: true, calibration: null },
  ];
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const version = /\/previews\/(\d+)$/.exec(path)?.[1];
    if (version) {
      const body = previews.get(Number(version));
      return body
        ? route.fulfill({ body, contentType: "application/octet-stream" })
        : route.fulfill({ status: 404, json: {} });
    }
    if (path.endsWith("/lod")) return route.fulfill({ status: 404, json: {} });
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: roster, elements, events: [] } });
    if (path.endsWith("/sensors")) return route.fulfill({ json: roster });
    if (path.endsWith("/live/wake")) return route.fulfill({ json: {} });
    return route.fulfill({ json: scene });
  });
  await page.goto("/scene.html#" + scene.id);
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  const chunks = elements.filter((e) => e.layer === "mesh").length;
  await expect(stage).toHaveAttribute("data-mesh", String(chunks), { timeout: 90000 });
  await expect(canvas).toHaveAttribute("data-photo-at", /\d+/, { timeout: 90000 });
  // Let photo reads and selection finish (or Spark settle on a splat build).
  await page.waitForTimeout(20000);
  // 10 s of 30 Hz poses walking the keyframe path.
  const path = elements
    .filter((e) => e.class === "keyframe")
    .sort((a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt))
    .map((e) => e.pose);
  const packets = Array.from({ length: 300 }, (_, i) =>
    Array.from(
      encode({
        kind: "pose",
        values: path[Math.floor((i / 300) * path.length)]!,
        ms: Date.now() + i * 33,
      }),
    ),
  );
  const frames = await page.evaluate(async (list) => {
    const times: number[] = [];
    let run = true;
    const tick = (t: number) => {
      times.push(t);
      if (run) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
    for (const data of list) {
      window.dispatchEvent(new CustomEvent("fixture", { detail: { topic: "pose", data } }));
      await new Promise((r) => setTimeout(r, 33));
    }
    run = false;
    return times;
  }, packets);
  const lag = await page.evaluate(() =>
    (
      window as unknown as {
        sceneBench: { samples: { topic: string; received: number; drawn: number }[] };
      }
    ).sceneBench.samples
      .filter((s) => s.topic === "pose" && s.drawn)
      .map((s) => s.drawn - s.received),
  );
  // Orbit, as bench-office does.
  const box = (await canvas.boundingBox())!;
  const cx = box.x + box.width / 2,
    cy = box.y + box.height / 2;
  await page.evaluate(() => {
    const w = window as unknown as { frames_: number[]; stopFrames: boolean };
    w.frames_ = [];
    w.stopFrames = false;
    const tick = (t: number) => {
      w.frames_.push(t);
      if (!w.stopFrames) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  const start = Date.now();
  let i = 0;
  while (Date.now() - start < 10000) {
    const a = (i++ / 60) * Math.PI * 2;
    await page.mouse.move(cx + Math.cos(a) * 200, cy + Math.sin(a) * 60);
    await page.waitForTimeout(16);
  }
  await page.mouse.up();
  const orbit = await page.evaluate(() => {
    const w = window as unknown as { frames_: number[]; stopFrames: boolean };
    w.stopFrames = true;
    return w.frames_;
  });
  const gaps = (t: number[]) => t.slice(1).map((v, k) => v - t[k]!);
  const result = {
    scene: scene.id,
    poseLagMs: stats(lag),
    poseFrameMs: stats(gaps(frames)),
    orbitFrameMs: stats(gaps(orbit)),
    orbitFps: (orbit.length - 1) / ((orbit.at(-1)! - orbit[0]!) / 1000),
    textured: await canvas.getAttribute("data-real-textured"),
    full: await canvas.getAttribute("data-real-full"),
    splats: await canvas.getAttribute("data-splats"),
  };
  console.info("REAL_BENCH", JSON.stringify(result));
  appendFileSync(out!, JSON.stringify(result) + "\n");
});
