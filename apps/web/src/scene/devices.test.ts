import { expect, test } from "vitest";
import { devices, expandRoster, receiving } from "./devices";

const phone = (id: string, extra: object = {}) => ({ id, name: "iPhone", kind: "phone", ...extra });

test("one iPhone with three scan sensors is one device, shown by its live sensor", () => {
  const rows = [phone("a"), phone("b", { track: {} }), phone("c")];
  const groups = devices(rows);
  expect(groups).toHaveLength(1);
  expect(groups[0]?.primary.id).toBe("b");
  expect(groups[0]?.members.map((s) => s.id)).toEqual(["a", "b", "c"]);
});

test("server device ids win over names, and two streaming phones stay apart", () => {
  expect(
    devices([
      phone("a", { deviceId: "x" }),
      phone("b", { deviceId: "y" }),
      phone("c", { deviceId: "x" }),
    ]).map((g) => g.members.length),
  ).toEqual([2, 1]);
  expect(devices([phone("a", { track: {} }), phone("b", { track: {} }), phone("c")])).toHaveLength(
    2,
  );
  expect(
    devices([
      { id: "t1", name: "Door", kind: "tapo" },
      { id: "t2", name: "Door", kind: "tapo" },
    ]),
  ).toHaveLength(2);
});

test("a live alias keeps the physical device when the snapshot groups visits", () => {
  const rows = expandRoster([{ ...phone("latest"), deviceId: "x", aliases: ["previous"] }]);
  expect(rows.map((s) => s.id)).toEqual(["latest", "previous"]);
  expect(devices(rows)).toHaveLength(1);
});

test("a connected bridge track goes offline when frames stop", () => {
  const camera = { bridge: true, track: {}, lastFrame: 10000 };
  expect(receiving(camera, 11000)).toBe(true);
  expect(receiving(camera, 14000)).toBe(false);
  expect(receiving({ ...camera, track: undefined }, 11000)).toBe(false);
  expect(receiving({ bridge: true, track: {} }, 100)).toBe(false);
});

test("a camera needs newly decoded video even when notices continue", () => {
  for (const kind of ["browser", "camera", "onvif", "tapo", "rtsp"]) {
    const s = { kind, track: {}, lastFrame: 9900, lastDecoded: 1000 };
    expect(receiving(s, 10000)).toBe(false);
    expect(receiving({ ...s, lastDecoded: 9500 }, 10000)).toBe(true);
    expect(receiving({ ...s, lastDecoded: 9500, lastFrame: 1000 }, 10000)).toBe(false);
  }
});

test("a new video source has its own tile and needs fresh decoded frames", () => {
  const stream = { id: "feed", name: "Door", kind: "portable", track: {} };
  expect(devices([stream, { id: "two", name: "Door", kind: "camera" }])).toHaveLength(2);
  expect(receiving(stream, 10000)).toBe(false);
  expect(receiving({ ...stream, lastDecoded: 9900 }, 10000)).toBe(true);
});
