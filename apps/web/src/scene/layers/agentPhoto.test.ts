import { deflateSync } from "node:zlib";
import { expect, test } from "vitest";
import { agentPhoto } from "./agentPhoto";

function patch(flags = 1, pixels = 12) {
  const rgb = deflateSync(Uint8Array.from({ length: pixels }, (_, i) => i));
  const bytes = new Uint8Array(109 + rgb.length);
  const view = new DataView(bytes.buffer);
  bytes.set(new TextEncoder().encode("ATX1"));
  for (let i = 0; i < 4; i++) {
    view.setUint16(4 + 2 * i, 2, true);
    view.setUint16(100 + 2 * i, 2000, true);
  }
  [1, 0, 0, 0, 0, 0, 1, 2, 2, 1, 1].forEach((v, i) => view.setFloat64(12 + 8 * i, v, true));
  bytes[108] = flags;
  bytes.set(rgb, 109);
  return bytes.buffer;
}

test("ATX1 uses world-space camera rays, top-left UVs, selected triangles and exact sRGB", async () => {
  const mesh = await agentPhoto(patch());
  expect(mesh.geometry.index?.array).toEqual(new Uint16Array([0, 2, 1]));
  expect(Array.from(mesh.geometry.getAttribute("position").array).slice(0, 3)).toEqual([
    0.5, 0.5, -2,
  ]);
  expect(Array.from(mesh.geometry.getAttribute("uv").array).slice(0, 2)).toEqual([0.25, 0.25]);
  expect(mesh.material.map?.flipY).toBe(false);
  expect(mesh.material.map?.colorSpace).toBe("srgb");
  expect(mesh.material.map?.image).toHaveProperty(
    "data",
    new Uint8Array([0, 1, 2, 255, 3, 4, 5, 255, 6, 7, 8, 255, 9, 10, 11, 255]),
  );
  expect((await agentPhoto(patch(2))).geometry.index?.array).toEqual(new Uint16Array([1, 2, 3]));
});

test("ATX1 rejects unsupported flags, truncated or over-expanding RGB and invalid cameras", async () => {
  const bad = patch();
  new DataView(bad).setFloat64(12, NaN, true);
  for (const bytes of [
    bad,
    patch(0),
    patch(4),
    patch(1, 11),
    patch(1, 20_000),
    patch().slice(0, 108),
  ])
    await expect(agentPhoto(bytes)).rejects.toThrow();
});
