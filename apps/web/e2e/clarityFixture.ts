import type { Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { randomUUID } from "node:crypto";

/**
 * A place with one phone scan, every API route mocked: the scan's progress, the Higher quality
 * options and the timeline's activity spans are plain state the test changes as it goes.
 */

// Screenshots for review: CLARITY_SHOTS=<directory>, CLARITY_PREFIX=before|after.
const shots = process.env.CLARITY_SHOTS;
export const deviceScaleFactor = shots ? 2 : 1;
export async function shot(page: Page, name: string, hover = false) {
  if (!shots) return;
  mkdirSync(shots, { recursive: true });
  if (!hover) await page.mouse.move(0, 0);
  await page.screenshot({
    path: resolve(shots, (process.env.CLARITY_PREFIX ?? "after") + "-" + name + ".png"),
  });
}

/** A video track from the phone while `track` is set; an empty room otherwise. */
const livekit = (sensor: string, track: boolean) => `
  export const RoomEvent=new Proxy({},{get:(_,k)=>k}), Track={Kind:{Video:"video"}}
  export class Room {
    callbacks={}
    remoteParticipants=new Map()
    localParticipant={publishData:async()=>{}}
    on(key,fn){this.callbacks[key]=fn}
    async connect(){
      // A test sends what the live services would: a committed change of the place.
      addEventListener("fixture-state",e=>this.callbacks.DataReceived(new TextEncoder().encode(JSON.stringify(e.detail)),{identity:"worker:fixture"},null,"state"))
      if (!${track}) return
      const person={identity:"sensor:${sensor}"}
      this.remoteParticipants.set(person.identity,person)
      const frame=document.createElement("canvas")
      frame.width=320; frame.height=180
      const ctx=frame.getContext("2d")
      ctx.fillStyle="#367d99"; ctx.fillRect(0,0,320,180)
      ctx.fillStyle="white"; ctx.font="20px sans-serif"; ctx.fillText("Simulated",110,95)
      const stream=frame.captureStream(3)
      setInterval(()=>{ctx.fillStyle="#367d99";ctx.fillRect(300,0,1,1)},300)
      this.callbacks.TrackSubscribed({kind:"video",attach:v=>{v.srcObject=stream},detach:()=>{},getRTCStatsReport:async()=>new Map()},null,person)
    }
    async disconnect(){}
  }`;

export type Step =
  "preparing" | "uploading" | "aligning" | "meshing" | "texturing" | "ready" | "failed";
export interface Progress {
  step: Step;
  fraction: number | null;
  failedStep: Exclude<Step, "preparing" | "ready" | "failed"> | null;
  error: string | null;
  updatedAt: string;
  improve: Omit<Progress, "improve"> | null;
}

const MIN = 60000;

export async function place(page: Page, { track = false, stopped = false, browser = false } = {}) {
  const now = Date.now();
  const iso = (ms: number) => new Date(ms).toISOString();
  const sensor = {
    id: randomUUID(),
    name: "iPhone",
    kind: "phone",
    simulated: true,
    calibration: null,
  };
  const scanId = randomUUID();
  // Two busy stretches an hour apart: 10 minutes, a 40 minute quiet gap, then 8 minutes.
  const scans = [
    {
      id: randomUUID(),
      sensorId: sensor.id,
      startedAt: iso(now - 60 * MIN),
      stoppedAt: iso(now - 50 * MIN),
      quality: "fast",
      method: "phone",
      pose: [0, 0, 0, 0, 0, 0, 1],
      residuals: {},
      result: "ok",
      captureId: null,
      buildJobId: null,
    },
    {
      id: scanId,
      sensorId: sensor.id,
      startedAt: iso(now - 10 * MIN),
      stoppedAt: stopped ? iso(now - 2 * MIN) : null,
      quality: null,
      method: "phone",
      pose: [0, 0, 0, 0, 0, 0, 1],
      residuals: {},
      result: "ok",
      captureId: null,
      buildJobId: null,
    },
  ];
  const state = {
    scene: {
      id: randomUUID(),
      name: "Studio",
      createdAt: iso(now - 60 * MIN),
      version: 3,
      scanId,
      stoppedAt: stopped ? iso(now - 2 * MIN) : (null as string | null),
      quality: null as string | null,
      upgradeQuality: null as string | null,
      keepImproving: false,
    },
    progress: null as Progress | null,
    spans: [
      { start: iso(now - 60 * MIN), end: iso(now - 50 * MIN) },
      { start: iso(now - 10 * MIN), end: iso(now - 2 * MIN) },
    ],
    lastChangeAt: iso(now - 2 * MIN) as string | null,
    calls: [] as { method: string; path: string; body: unknown }[],
    reads: [] as string[],
  };
  const events = [
    {
      id: randomUUID(),
      kind: "scan started",
      time: iso(now - 60 * MIN),
      payload: { provenance: "observed" },
      revises: null,
    },
    {
      id: randomUUID(),
      kind: "scan started",
      time: iso(now - 10 * MIN),
      payload: { provenance: "observed" },
      revises: null,
    },
  ];
  await page.addInitScript(
    (writeToken) => {
      localStorage.setItem(
        "twin.settings.v1",
        JSON.stringify({ state: { writeToken }, version: 3 }),
      );
    },
    (browser ? "hex_browser_" : "") + randomUUID(),
  );
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({ contentType: "text/javascript", body: livekit(sensor.id, track) }),
  );
  await page.route(/\/api\/v1\/scenes(\?.*)?$/, (route) => route.fulfill({ json: [state.scene] }));
  await page.route("**/api/v1/scenes/active", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/v1/scenes/*", (route) => route.fulfill({ json: state.scene }));
  await page.route("**/api/v1/scenes/*/**", (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    state.reads.push(path + url.search);
    if (request.method() !== "GET")
      state.calls.push({ method: request.method(), path, body: request.postDataJSON() as unknown });
    if (path.endsWith("/progress"))
      return state.progress
        ? route.fulfill({ json: state.progress })
        : route.fulfill({ status: 404, json: { detail: "Not Found" } });
    if (path.endsWith("/improve-options"))
      return route.fulfill({
        json: {
          options: [
            { id: "detail", label: "More detail", usd: [1, 3], minutes: 25 },
            { id: "texture", label: "Sharper texture", usd: [0.5, 1.5], minutes: 12 },
            { id: "area", label: "Focus area", usd: [1, 4], minutes: 30, needsFocus: true },
          ],
        },
      });
    if (path.endsWith("/improve")) {
      if (state.progress)
        state.progress = {
          ...state.progress,
          improve: {
            step: "aligning",
            fraction: null,
            failedStep: null,
            error: null,
            updatedAt: iso(Date.now()),
          },
        };
      return route.fulfill({ status: 202, json: { jobId: randomUUID() } });
    }
    if (path.endsWith("/activity"))
      return route.fulfill({ json: { spans: state.spans, lastChangeAt: state.lastChangeAt } });
    if (path.endsWith("/token")) return route.fulfill({ json: {} });
    if (path.endsWith("/snapshot"))
      return route.fulfill({
        json: { scene: state.scene, sensors: [sensor], elements: [], events, scans },
      });
    if (path.endsWith("/sensors")) return route.fulfill({ json: [sensor] });
    if (path.includes("/thumbnail") || path.endsWith("/lod"))
      return route.fulfill({ status: 404, json: {} });
    if (path.endsWith("/history"))
      return route.fulfill({
        json: { start: null, end: iso(Date.now()), sensors: [], elements: [] },
      });
    return route.fulfill({ json: state.scene });
  });
  return { state, sensor, scans, now, iso };
}

export const progress = (step: Step, fraction: number | null = null, extra = {}): Progress => ({
  step,
  fraction,
  failedStep: null,
  error: null,
  updatedAt: new Date().toISOString(),
  improve: null,
  ...extra,
});
