import { expect, test } from "vitest";
import { encode } from "@twin/live";
import { isManifest, meshBundle } from "./lod";

test("a level splits into its mesh packets and drops a torn tail", () => {
  const a = encode({
    kind: "add",
    anchor: 1,
    color: 1,
    ms: 1,
    values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
    indices: [0, 1, 2],
  });
  const b = encode({
    kind: "add",
    anchor: 2,
    color: 2,
    ms: 1,
    values: [0, 0, 1, 1, 0, 1, 0, 1, 1],
    indices: [0, 1, 2],
  });
  const all = new Uint8Array(a.length + b.length + 5);
  all.set(a);
  all.set(b, a.length);
  const chunks = meshBundle(all.buffer);
  expect(chunks.map((c) => c.anchor)).toEqual([1, 2]);
  expect(chunks[1]?.values[2]).toBe(1);
});

test("only well-formed manifests with scene-relative paths are used", () => {
  expect(isManifest({ version: 3, mesh: [{ level: 0, triangles: 10, path: "/lod/mesh/0" }] })).toBe(
    true,
  );
  expect(isManifest({ version: 3, mesh: [{ level: 0, triangles: 10, path: "https://x" }] })).toBe(
    false,
  );
  expect(isManifest({ version: 3, mesh: [null] })).toBe(false);
  expect(isManifest({ mesh: [] })).toBe(false);
  expect(isManifest(null)).toBe(false);
});
