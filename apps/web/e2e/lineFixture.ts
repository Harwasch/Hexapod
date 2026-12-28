import type { Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { place } from "./clarityFixture";

const MIN = 60_000;
const DAY = 24 * 60 * MIN;

/** A keyframe as the phone sends it: a small depth grid, then a JPEG that shows its number. */
async function keyframe(page: Page, k: number) {
  const image = await page.evaluate((k) => {
    const canvas = document.createElement("canvas");
    canvas.width = 320;
    canvas.height = 240;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = `hsl(${String(k * 47)} 45% 45%)`;
    ctx.fillRect(0, 0, 320, 240);
    ctx.fillStyle = "white";
    ctx.font = "bold 90px sans-serif";
    ctx.fillText(String(k), 130, 150);
    return canvas.toDataURL("image/jpeg", 0.8).split(",")[1]!;
  }, k);
  const grid = Buffer.alloc(24 + 8 * 6 * 2);
  grid.write("T2KF");
  grid.writeUInt16LE(8, 4);
  grid.writeUInt16LE(6, 6);
  [0.8, 1.07, 0.5, 0.5].forEach((v, i) => grid.writeFloatLE(v, 8 + 4 * i));
  for (let i = 24; i < grid.length; i += 2) grid.writeUInt16LE(2000, i);
  return Buffer.concat([grid, Buffer.from(image, "base64")]);
}

/** Four days of one phone and two cameras, with camera and people events. */
export async function days(page: Page, options: { track?: boolean; short?: boolean } = {}) {
  const base = await place(page, { stopped: !options.track, track: options.track });
  const { sensor, iso, state } = base;
  const noon = new Date().setHours(12, 0, 0, 0) - DAY;
  const cameras = ["Door camera", "Room camera"].map((name) => ({
    id: randomUUID(),
    name,
    kind: "tapo",
    bridge: true,
    simulated: true,
    calibration: null,
  }));
  const [door, room] = cameras.map((c) => c.id) as [string, string];
  const scan = (at: number, minutes: number) => ({
    ...base.scans[0]!,
    id: randomUUID(),
    startedAt: iso(at),
    stoppedAt: iso(at + minutes * MIN),
  });
  const scans = [scan(noon - 13 * DAY, 1.5), scan(noon - 7 * DAY, 2), scan(noon, 90)];
  if (options.short) scans.push(scan(noon + 150 * MIN, 0.5));
  if (options.track) scans.push({ ...base.scans[1]!, stoppedAt: null as unknown as string });
  const span = (at: number, hours: number) => ({
    start: iso(at),
    end: iso(at + hours * 60 * MIN),
  });
  const event = (kind: string, at: number, label: string, camera: string) => ({
    id: randomUUID(),
    kind,
    time: iso(at),
    payload: { label, provenance: "inferred", evidenceRefs: [camera + ":" + String(at)] },
    elementRefs: [],
    version: 1,
    sensorId: null,
    revises: null,
  });
  const events = [
    event("changed", noon - 4 * 60 * MIN, "Camera view", door),
    event("entered", noon - 2 * 60 * MIN, "person", door),
    event("lost", noon - 119 * MIN, "person", door),
    event("entered", noon - 118 * MIN, "pet", room),
    event("lost", noon - 117 * MIN, "pet", room),
    event("changed", noon + 60 * MIN, "Camera view", room),
    event("changed", noon + 200 * MIN, "Camera view", door),
  ];
  const photos = await Promise.all([1, 2, 3, 4, 5].map((k) => keyframe(page, k)));
  const elements = photos.map((_, k) => ({
    id: `kf:${sensor.id}:${String(k)}`,
    version: 100 + k,
    class: "keyframe",
    layer: "photo",
    createdAt: iso(noon - 13 * DAY + k * 20_000),
    supersededAt: null,
    pose: [0, 1.2, 0, 0, Math.sin(k / 2), 0, Math.cos(k / 2)],
    bounds: [-2, 0, -2, 2, 2.5, 2],
    provenance: "observed",
    evidenceRefs: [sensor.id],
  }));
  const sensors = [sensor, ...cameras];
  const scene = { ...state.scene, createdAt: iso(noon - 13 * DAY), version: 200 };
  const deleted: string[] = [];
  await page.route("**/api/v1/scenes/*/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === "DELETE") {
      deleted.push(path);
      scans.splice(
        scans.findIndex((s) => path.includes(s.id)),
        1,
      );
      return route.fulfill({ json: { restoreUntil: iso(Date.now() + DAY) } });
    }
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors, elements, events, scans } });
    if (path.endsWith("/sensors")) return route.fulfill({ json: sensors });
    if (path.endsWith("/history"))
      return route.fulfill({
        json: {
          start: null,
          end: iso(Date.now()),
          sensors: sensors.map((s) => ({
            ...s,
            registeredAt: scene.createdAt,
            retiredAt: null,
            calibrations: [],
          })),
          elements,
        },
      });
    if (path.endsWith("/activity"))
      return route.fulfill({
        json: {
          spans: [],
          lastChangeAt: null,
          sensors: [
            { id: door, spans: [span(noon - 5 * 60 * MIN, 10)] },
            { id: room, spans: [span(noon - 5 * 60 * MIN, 4), span(noon, 5)] },
          ],
        },
      });
    const version = /\/previews\/(\d+)$/.exec(path)?.[1];
    if (version) return route.fulfill({ body: photos[Number(version) - 100] ?? Buffer.alloc(0) });
    return route.fallback();
  });
  return { ...base, scene, scans, events, noon, deleted };
}
