import { expect, test } from "vitest";
import type { Element, Snapshot } from "./store";
import { recorded, segments } from "./ScanTrace";

const iso = (n: number) => new Date(n * 1000).toISOString();
const scan = { sensorId: "phone", startedAt: iso(1), stoppedAt: iso(5) } as NonNullable<
  Snapshot["scans"]
>[number];
function photo(n: number, id = "phone"): Element {
  return {
    id: "kf:" + id + ":" + String(n),
    layer: "photo",
    class: "keyframe",
    pose: [n, 0, 0, 0, 0, 0, 1],
    version: n,
    createdAt: iso(n),
    supersededAt: null,
    evidenceRefs: [id],
    bounds: [0, 0, 0, 5, 2, 2],
    provenance: "observed",
  };
}

test("only current photos from the right phone and visit, in capture order", () => {
  const photos = [
    photo(6),
    photo(4),
    photo(3, "other"),
    photo(5),
    photo(0),
    photo(1),
    { ...photo(2), supersededAt: iso(3) },
    { ...photo(3), pose: [NaN, 0, 0, 0, 0, 0, 1] },
  ];
  expect(recorded(scan, photos).map((p) => p.version)).toEqual([1, 4, 5]);
  expect(recorded({ ...scan, sensorId: null }, photos)).toEqual([]);
  expect(recorded(undefined, photos)).toEqual([]);
});

test("an upload draws only the confirmed prefix, not a line to the next pose", () => {
  const photos = [1, 2, 3, 4, 5].map((n) => photo(n));
  expect(segments(photos, "Uploading", null)).toEqual({ paths: [], frames: [] });
  const { paths, frames } = segments(photos, "Uploading", 0.59);
  expect(paths.map((p) => p.x)).toEqual([1, 2]);
  expect(frames).toHaveLength(16);
  expect(frames[0]?.x).toBeCloseTo(0.935);
  expect(frames[8]?.x).toBeCloseTo(1.935);
});
test("a stage starts its own lights, with no guess between readings", () => {
  const photos = [1, 2, 3, 4, 5].map((n) => photo(n));
  const building = segments(photos, "Building", null);
  expect(building.paths.at(-1)?.x).toBe(5);
  expect(building.frames).toEqual([]);
  expect(segments(photos, "Aligning", 0.8).frames).toHaveLength(4 * 8);
  expect(segments(photos, "Building", 0.25).frames).toHaveLength(8);
  const many = Array.from({ length: 1000 }, (_, i) => photo(i));
  const { paths, frames } = segments(many, "Uploading", 0.79);
  expect(paths).toHaveLength(256 * 2);
  expect(paths.at(-1)?.x).toBe(789);
  expect(frames).toHaveLength(25 * 8);
});
