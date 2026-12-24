import { expect, test } from "@playwright/test";
import { encode } from "@twin/live";
import { resolve } from "node:path";
import { randomUUID } from "node:crypto";
import type { Element } from "../src/scene/store";

// Substitute only the room transport. The viewer still subscribes, decodes v1
// packets, attaches a real MediaStream and consumes the worker's state delta.
test("a place builds up from recorded frames and a live phone", async ({ page }) => {
  const scene = {
    id: randomUUID(),
    name: "Studio",
    createdAt: new Date(Date.now() - 60000).toISOString(),
    version: 2,
  };
  const sensor = {
    id: randomUUID(),
    name: "Phone",
    kind: "phone",
    simulated: true,
    calibration: null,
  };
  const time = Date.now() - 5000;
  const element = (version: number, x: number): Element => ({
    id: "kf:" + sensor.id + ":" + String(version),
    version,
    class: "keyframe",
    layer: "photo",
    createdAt: new Date(time + version).toISOString(),
    supersededAt: null,
    pose: [x, 1.5, 2, 0, 0, 0, 1],
    bounds: [-2, 0, -2, 2, 3, 2],
    provenance: "observed",
    evidenceRefs: [sensor.id],
  });
  const elements = [element(1, -1.2), element(2, 0.4)];
  const jpeg = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 256;
    canvas.height = 192;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = "#95cae8";
    ctx.fillRect(0, 0, 256, 192);
    ctx.fillStyle = "#c27631";
    ctx.fillRect(0, 138, 256, 54);
    ctx.fillStyle = "#fdf1ca";
    ctx.fillRect(40, 22, 120, 86);
    return canvas.toDataURL("image/jpeg").split(",")[1]!;
  });
  const grid = Buffer.alloc(24 + 32 * 24 * 2);
  grid.write("T2KF");
  grid.writeUInt16LE(32, 4);
  grid.writeUInt16LE(24, 6);
  [1, 1, 0.5, 0.5].forEach((v, i) => grid.writeFloatLE(v, 8 + 4 * i));
  for (let i = 24; i < grid.length; i += 2) grid.writeUInt16LE(3000, i);
  const bytes = Buffer.concat([grid, Buffer.from(jpeg, "base64")]);
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    callbacks={}
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(key,fn){this.callbacks[key]=fn}
    async connect(){
      const person={identity:"sensor:${sensor.id}"}
      this.remoteParticipants.set(person.identity,person)
      const frame=document.createElement("canvas")
      const ctx=frame.getContext("2d")
      ctx.fillStyle="#367d99"
      ctx.fillRect(0,0,300,150)
      ctx.fillStyle="white"
      ctx.font="22px sans-serif"
      ctx.fillText("Simulated camera",55,80)
      const stream=frame.captureStream(3)
      this.callbacks.TrackSubscribed({kind:"video",attach:v=>{v.srcObject=stream;ctx.fillRect(0,0,1,1)},detach:()=>{},getRTCStatsReport:async()=>new Map()},null,person)
      window.addEventListener("fixture",e=>{
        const {topic,data}=e.detail
        this.callbacks.DataReceived(new Uint8Array(data),topic==="state"?{identity:"worker:fixture"}:person,null,topic)
      })
    }
    async disconnect(){}
  }`,
    }),
  );
  await page.route("**/api/v1/scenes/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.includes("/previews/"))
      return route.fulfill({ body: bytes, contentType: "application/octet-stream" });
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [sensor], elements, events: [] } });
    return route.fulfill({ json: path.endsWith("/sensors") ? [sensor] : scene });
  });
  const send = async (topic: string, data: Uint8Array) =>
    page.evaluate(
      (detail) => {
        window.dispatchEvent(new CustomEvent("fixture", { detail }));
      },
      { topic, data: Array.from(data) },
    );
  const shot = async (name: string) => {
    if (process.env.R12_SHOTS === "1")
      await page.screenshot({
        path: resolve(import.meta.dirname, "../../../docs/live-reality/r12-shots/" + name + ".jpg"),
        quality: 85,
      });
  };
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  const toggle = async (name: string) => {
    await page.locator("nav").getByRole("button", { name, exact: true }).click();
  };
  await page.goto("/scene.html#" + scene.id);
  await expect(page.getByRole("slider", { name: "Time" })).toBeVisible();
  await expect(canvas).toHaveAttribute("data-photo-at", /\d+/);
  await expect(stage).toHaveAttribute("data-keyframes", "2");
  await expect(stage).toHaveAttribute("data-photo-visible", "true");
  await toggle("Shape");
  await expect(stage).toHaveAttribute("data-photo-visible", "false");
  await expect(stage).toHaveAttribute("data-mesh-visible", "true");
  await expect(stage).toHaveAttribute("data-mesh", "2");
  // The Mesh layer is displaying photo depth fallback, not stored room planes.
  await expect(stage).toHaveAttribute("data-walls", "0");
  await toggle("Trail");
  await toggle("Live");
  await toggle("Model");
  const empty = await canvas.screenshot();
  async function drawn(name: string) {
    await expect.poll(async () => !(await canvas.screenshot()).equals(empty)).toBe(true);
    await shot(name);
  }
  await toggle("Real");
  await drawn("photo");
  await toggle("Shape");
  await drawn("mesh");
  await send(
    "mesh",
    encode({
      kind: "add",
      anchor: 1,
      color: 0xa6c6e8,
      ms: time,
      values: [-2, 0, 0, 2, 0, 0, 0, 3, 0],
      indices: [0, 1, 2],
    }),
  );
  await expect(stage).toHaveAttribute("data-mesh", "1");
  await expect(stage).toHaveAttribute("data-walls", "1");
  // Replacing an anchor in place leaves the child count unchanged.
  await send(
    "mesh",
    encode({
      kind: "update",
      anchor: 1,
      color: 0xa6c6e8,
      ms: time + 1,
      values: [-2, 0, 0, 2, 0, 0, 0, 0, -3],
      indices: [0, 1, 2],
    }),
  );
  await expect(stage).toHaveAttribute("data-walls", "0");
  await toggle("Model");
  await toggle("Trail");
  await expect(stage).toHaveAttribute("data-cameras-visible", "true");
  await expect(stage).toHaveAttribute("data-live-visible", "false");
  await drawn("cameras");
  await send(
    "state",
    new TextEncoder().encode(
      JSON.stringify({ op: "upsert", ms: time + 3, version: 3, element: element(3, 1.4) }),
    ),
  );
  await expect(stage).toHaveAttribute("data-keyframes", "3");
  await toggle("Trail");
  await toggle("Live");
  for (const x of [0, 1])
    await send("pose", encode({ kind: "pose", values: [x, 1, 1, 0, 0, 0, 1], ms: time + x }));
  await expect(stage).toHaveAttribute("data-trail", "2");
  await expect(page.locator("video")).toBeVisible();
  await expect
    .poll(() => page.locator("video").evaluate((v) => (v as HTMLVideoElement).videoWidth))
    .toBeGreaterThan(0);
  await drawn("live");
  await toggle("Live");
  await expect(page.locator("video")).toBeHidden();
  await expect(
    page.locator("nav").getByRole("button", { name: "Model", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  // Empty until an agent model commits: no words, a dimmed chip.
  await expect(stage).toHaveAttribute("data-agent-empty", "true");
  await expect(page.locator(".agent-key")).toHaveCount(0);
  await shot("agent-empty");
  const model = {
    ...element(4, 0),
    id: "agent:model",
    class: "scene",
    layer: "agent",
    parts: [{ pose: [0, 1, 0, 0, 0, 0, 1], size: [3, 2, 2], color: 0x91bedf }],
  };
  await send(
    "state",
    new TextEncoder().encode(
      JSON.stringify({ op: "upsert", ms: time + 4, version: 4, element: model }),
    ),
  );
  await expect(stage).toHaveAttribute("data-agent-model", "4");
  await expect(stage).toHaveAttribute("data-agent-empty", "false");
  await drawn("agent");
});
