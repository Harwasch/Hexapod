import { describe, expect, it } from "vitest";
import { decode, encode } from "./mesh.js";

const bytes = (n) => Uint8Array.from({ length: n }, (_, i) => (i * 151 + (i >> 3) * 7) & 255);

describe("packed 3D files", () => {
  // Wrap-around differences and an odd vertex count (so later streams start unaligned) included.
  it.each([
    ["a place", { verts: 7, idx: 9, parts: [] }, 7 * 10 + 9 * 4],
    ["a kit", { verts: 5, idx: 11, parts: {} }, 5 * 16 + 11 * 2],
    ["a studio kit", { studio: 1, verts: 5, idx: 11, parts: {} }, 5 * 16 + 11 * 2],
  ])("give back exactly what went in: %s", (_, meta, size) => {
    const raw = bytes(size);
    const back = decode(encode(meta, raw.buffer).buffer);
    expect(back.meta).toEqual(meta);
    expect(new Uint8Array(back.geometry)).toEqual(raw);
  });

  it("refuse geometry that is not the size the header names", () => {
    expect(() => encode({ verts: 7, idx: 9, parts: [] }, new ArrayBuffer(12))).toThrow("12 bytes");
  });
});

it("rejects a truncated studio stream before uploading any part", () => {
  const data = encode({ studio: 1, verts: 3, idx: 3, parts: {} }, new ArrayBuffer(54));
  expect(() => decode(data.slice(0, -1).buffer)).toThrow("geometry length");
});
