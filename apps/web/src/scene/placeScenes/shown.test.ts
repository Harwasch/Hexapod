import { renderHook } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { useRoomFraming } from "../useRoomFraming";
import { memory, type Element, type Snapshot } from "../store";
import { publisher, shownScenes } from "./shown";

type Scan = NonNullable<Snapshot["scans"]>[number];
const time = (hour: number) => new Date(Date.UTC(2026, 11, 30, hour)).toISOString();
const scan = (id: string, hour: number, more: Partial<Scan> = {}) =>
  ({
    id,
    sensorId: "s-" + id,
    startedAt: time(hour),
    stoppedAt: time(hour + 1),
    pose: [0, 0, 0, 0, 0, 0, 1],
    result: "ok",
    sceneGroup: "old",
    placement: "locked",
    ...more,
  }) as Scan;
const row = (id: string, version: number, hour = 1) =>
  ({
    id,
    version,
    class: "chunk",
    layer: "mesh",
    createdAt: time(hour),
    supersededAt: null,
    pose: [0, 0, 0, 0, 0, 0, 1],
    bounds: [],
    provenance: "observed",
    evidenceRefs: [],
  }) as unknown as Element;
const apart = { sceneGroup: "new", placement: "approximate" as const };
const scans = [scan("a", 1), scan("b", 2), scan("c", 5, apart)];
const rows = [row("mesh:s-a:1", 1), row("kf:s-b:9", 2), row("real:s-c:lod0", 3, 5)];

test("the sensor an element belongs to", () => {
  expect(
    ["mesh:x:1", "kf:x:2", "real:x:lod0", "tile:kf:x:2", "tile:place", "agent:model:x"].map(
      publisher,
    ),
  ).toEqual(["x", "x", "x", "x", undefined, undefined]);
});

test("a scan that has not lined up is never drawn over the others", () => {
  const { choices, current, hidden } = shownScenes(scans, rows, null);
  expect(choices.map((c) => [c.key, c.aligned])).toEqual([
    ["old", true],
    ["new", false],
  ]);
  // The newest is what they just scanned.
  expect(current).toBe("new");
  expect([...hidden].sort()).toEqual(["s-a", "s-b"]);
  const place = shownScenes(scans, rows, { key: "old", newest: 0 });
  expect([...place.hidden]).toEqual(["s-c"]);
  // Only to line it up by hand are both on screen.
  expect(shownScenes(scans, rows, { key: "new", newest: 0, over: true }).hidden.size).toBe(0);
});

test("two loose scans never share the screen either", () => {
  const more = [...scans, scan("d", 7, { sceneGroup: "newer", placement: "approximate" })];
  const seen = [...rows, row("mesh:s-d:1", 4)];
  expect([...shownScenes(more, seen, null).hidden].sort()).toEqual(["s-a", "s-b", "s-c"]);
  const over = shownScenes(more, seen, { key: "newer", newest: 0, over: true });
  expect([...over.hidden]).toEqual(["s-c"]);
});

test("scans that are lined up, by any means, are drawn together", () => {
  for (const placement of ["locked", "hand", "relocalized"] as const) {
    const joined = [scan("a", 1), scan("c", 5, { sceneGroup: "new", placement })];
    expect(shownScenes(joined, rows, null)).toMatchObject({ choices: [], current: "old" });
    expect(shownScenes(joined, rows, null).hidden.size).toBe(0);
  }
  expect(shownScenes([], rows, null).hidden.size).toBe(0);
});

test("an empty newest scan does not blank the place, a running one takes over", () => {
  const nothing = rows.slice(0, 2);
  expect(shownScenes(scans, nothing, null).current).toBe("old");
  const running = [scan("a", 1), scan("c", 5, { ...apart, stoppedAt: null })];
  expect(shownScenes(running, nothing, null).current).toBe("new");
});

test("the store draws one scene, keeps a choice until the next scan, and goes back in time", () => {
  const state = memory();
  const snapshot = {
    scene: { id: "p", name: "P", createdAt: time(0), version: 3 },
    sensors: [],
    elements: rows,
    events: [],
    scans,
  } as unknown as Snapshot;
  state.load(snapshot);
  const ids = (ms = Infinity) => state.at(ms).elements.map((e) => e.id);
  expect(ids()).toEqual(["real:s-c:lod0"]);
  const before = state.scenes(Infinity);
  expect(state.scenes(Infinity)).toBe(before);
  state.choose("old");
  expect(ids()).toEqual(["mesh:s-a:1", "kf:s-b:9"]);
  expect(state.at(Infinity).all).toHaveLength(3);
  // Lined up since: everything is drawn.
  state.load({ ...snapshot, scans: scans.map((s) => ({ ...s, placement: "locked" })) });
  expect(ids()).toHaveLength(3);
  // The next scan is shown even after a choice made before it.
  const next = scan("d", 9, { ...apart, sceneGroup: "next", stoppedAt: null });
  state.load({ ...snapshot, scans: [...scans, next] });
  expect(state.scenes(Infinity).current).toBe("next");
  // At an instant before the loose scan, the place as it was.
  const past = { ...snapshot, scans: scans.slice(0, 2) };
  state.store.setState({ review: past });
  expect(ids(Date.parse(time(3)))).toEqual(["mesh:s-a:1", "kf:s-b:9"]);
});

test("placed cameras open the place, except during a new recording or after a choice", () => {
  expect(shownScenes(scans, rows, null, true)).toMatchObject({ current: "old", aligned: true });
  const running = [...scans, scan("d", 7, { ...apart, stoppedAt: null })];
  expect(shownScenes(running, rows, null, true)).toMatchObject({ current: "new", aligned: false });
  for (const over of [false, true])
    expect(shownScenes(scans, rows, { key: "new", newest: 0, over }, true)).toMatchObject({
      current: "new",
      aligned: false,
    });
  expect(shownScenes([scan("a", 1, apart)], rows, null).aligned).toBe(false);
  // A scan placed by GPS inside the place's own group does not make the place wrong.
  const mixed = [scan("a", 1, { sceneGroup: "new" }), scan("b", 2, apart)];
  expect(shownScenes(mixed, rows, null).aligned).toBe(true);
  expect(shownScenes([], rows, null).aligned).toBe(true);
});

const camera = {
  id: "fixed",
  kind: "tapo",
  calibration: {
    registration: "registered",
    resolution: [640, 360],
    intrinsics: [500, 500, 320, 180],
  },
};
const snapshot = {
  scene: { id: "p", name: "P", createdAt: time(0), version: 3 },
  scans,
  elements: rows,
  events: [],
  sensors: [camera],
} as unknown as Snapshot;

test("a placed camera can arrive once, never after a gesture or a person's choice", () => {
  const state = memory();
  state.load(snapshot);
  expect(state.scenes(Infinity).current).toBe("new");
  state.cameraArrived();
  expect(state.scenes(Infinity).current).toBe("old");
  state.load(snapshot);
  expect(state.scenes(Infinity).current).toBe("old");
  state.choose("new", true);
  state.cameraArrived();
  expect(state.scenes(Infinity)).toMatchObject({ current: "new", aligned: false });
  const moved = memory();
  moved.load(snapshot);
  moved.touched();
  moved.load({ ...snapshot, presentSensorIds: ["fixed"] });
  moved.cameraArrived();
  expect(moved.scenes(Infinity).current).toBe("new");
});

test("only a present registered camera or measured phone counts, including a grouped phone", () => {
  function open(sensor: unknown, present: string, more: Partial<Scan> = {}) {
    const state = memory();
    state.load({
      ...snapshot,
      scans: [scan("a", 1, more), ...scans.slice(1)],
      sensors: [sensor as Snapshot["sensors"][number]],
      presentSensorIds: [present],
    });
    return state.scenes(Infinity).current;
  }
  expect(open(camera, "fixed")).toBe("old");
  expect(open(camera, "other")).toBe("new");
  expect(
    open({ ...camera, calibration: { ...camera.calibration, registration: "drift" } }, "fixed"),
  ).toBe("new");
  const phone = { ...camera, id: "s-c", kind: "phone", aliases: ["s-a"] };
  expect(open(phone, "s-a", { result: "relocalized", placement: "relocalized" })).toBe("old");
  expect(open(phone, "s-a", { result: "confirmed", placement: "locked" })).toBe("old");
  expect(open(phone, "s-a", { result: "confirmed", placement: "hand" })).toBe("new");
  expect(open(phone, "s-c")).toBe("new");
});

test("mobile framing follows the first camera even when no element changed", () => {
  const state = memory();
  state.load({
    ...snapshot,
    elements: rows.map((e, i) => ({ ...e, bounds: [10 * i, 0, 0, 10 * i + 2, 2, 2] })),
  });
  const host = document.createElement("div");
  Object.defineProperties(host, { clientWidth: { value: 390 }, clientHeight: { value: 640 } });
  type Session = NonNullable<Parameters<typeof useRoomFraming>[1]>;
  const look = vi.fn<Session["view"]["look"]>();
  const session = { state, view: { look, reset: vi.fn() } } as unknown as Session;
  const { result } = renderHook(() => useRoomFraming({ current: host }, session, true));
  result.current();
  expect(look.mock.calls.at(-1)?.[1][0]).toBe(21);
  state.cameraArrived();
  expect(look.mock.calls.at(-1)?.[1][0]).toBe(6);
});

test("a visible unregistered approximate scan needs an anchor for Draw", () => {
  const loose = scan("c", 5, { ...apart, result: "unregistered" });
  const visible = [row("kf:s-c:42", 1)];
  for (const preferPlace of [true, false]) {
    const shown = shownScenes([loose], visible, null, preferPlace);
    expect(shown.aligned).toBe(false);
    expect(shown.current).toBeNull();
    expect(shown.hidden.size).toBe(0);
    expect(shownScenes([loose], [], null, preferPlace).aligned).toBe(true);
    expect(shownScenes([scans[0]!, loose], visible, null, preferPlace).aligned).toBe(true);
  }
});
