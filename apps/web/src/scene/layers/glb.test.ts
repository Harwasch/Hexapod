import { afterEach, expect, test, vi } from "vitest";
import * as T from "three";
import { glb } from "./glbFixture";
import { MODELS_CAP } from "../gpuMemory";
import { contents, kept, pageSide, pictureSize, readGlb } from "./glb";

const MB = 1024 * 1024;

/** A JPEG's start with a frame header of this size. */
function jpeg(width: number, height: number) {
  const b = new Uint8Array(64);
  const at = new DataView(b.buffer);
  at.setUint16(0, 0xffd8);
  at.setUint16(2, 0xffe0);
  at.setUint16(4, 16);
  at.setUint16(20, 0xffc0);
  at.setUint16(22, 17);
  at.setUint16(25, height);
  at.setUint16(27, width);
  return b;
}
const room = (side: number) =>
  glb([0, 0, 0, 1, 0, 0, 0, 1, 0], [0, 1, 2], {
    uvs: [0, 0, 1, 0, 0, 1],
    jpeg: jpeg(side, side),
  });

afterEach(() => {
  vi.unstubAllGlobals();
});

test("reads a picture's size from its header", () => {
  expect(pictureSize(jpeg(8192, 4096))).toEqual({ width: 8192, height: 4096 });
  expect(pictureSize(new Uint8Array(3)).width).toBe(8192);
});

test("reads what a model holds from its headers", () => {
  const { pictures, geometry } = contents(room(4096));
  expect(pictures).toEqual([{ width: 4096, height: 4096 }]);
  expect(geometry).toBe(9 * 4 + 3 * 4 + 6 * 4);
});

test("a phone gets one full room scan, and a light version of the other", () => {
  const light = { pictures: [{ width: 2048, height: 2048 }], geometry: 1.5 * MB };
  const scan = { pictures: [{ width: 4096, height: 4096 }], geometry: 32 * MB };
  const file = 40 * MB;
  let held = 2 * kept(light, 2048);
  const side = pageSide(scan, file, MODELS_CAP - held);
  expect(side).toBeGreaterThanOrEqual(4096);
  held += kept(scan, side ?? 0);
  expect(pageSide(scan, file, MODELS_CAP - held)).toBeNull();
  // Larger pages are made smaller rather than left out.
  const large = { pictures: [{ width: 8192, height: 8192 }], geometry: 16 * MB };
  expect(pageSide(large, file, MODELS_CAP)).toBeLessThan(8192);
  expect(kept(large, 8192)).toBeGreaterThan(MODELS_CAP);
});

test.each([
  "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/143.0.0.0 Mobile/15E148 Safari/604.1",
  "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1",
])("decodes pictures as bitmaps, made smaller, in any iPhone browser", async (userAgent) => {
  vi.stubGlobal("navigator", { userAgent });
  const decode = vi.fn((_: Blob, options: ImageBitmapOptions) =>
    Promise.resolve({ width: options.resizeWidth, height: options.resizeHeight }),
  );
  vi.stubGlobal("createImageBitmap", decode);
  vi.stubGlobal("fetch", () => Promise.resolve(new Response(jpeg(8192, 8192))));
  const scene = await readGlb(room(8192), 2048);
  const maps: (T.Texture | null)[] = [];
  scene.traverse((node) => {
    if (node instanceof T.Mesh) maps.push((node.material as T.MeshStandardMaterial).map);
  });
  expect(maps).toHaveLength(1);
  expect(maps[0]?.image).toEqual({ width: 2048, height: 2048 });
  expect(decode).toHaveBeenCalledOnce();
});

test("a picture that can't be decoded fails, rather than leaving the model white", async () => {
  vi.stubGlobal("createImageBitmap", () => Promise.reject(Error("no")));
  vi.stubGlobal("fetch", () => Promise.resolve(new Response(jpeg(64, 64))));
  await expect(readGlb(room(64))).rejects.toThrow("Model picture unavailable");
});
