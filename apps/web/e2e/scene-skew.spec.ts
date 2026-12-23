import { expect, test } from "@playwright/test";
// Regression: the live head ignores this laptop's clock (R13). A server ahead by two minutes hid every photo.
import { randomUUID } from "node:crypto";
import type { Element } from "../src/scene/store";

// Substitute only the room transport. The viewer still subscribes, decodes v1
// packets, attaches a real MediaStream and consumes the worker's state delta.
test("photos show when the server clock is ahead", async ({ page }) => {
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
  const time = Date.now() + 120000;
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
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  await page.goto("/scene.html#" + scene.id);
  await expect(page.getByRole("slider", { name: "Time" })).toBeVisible();
  await expect(canvas).toHaveAttribute("data-photo-at", /\d+/);
  await expect(stage).toHaveAttribute("data-keyframes", "2");
});
