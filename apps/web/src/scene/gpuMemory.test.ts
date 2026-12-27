import { expect, test } from "vitest";
import * as T from "three";
import { gpuBytes, gpuCap } from "./gpuMemory";

test("counts each buffer and texture once, however often it is drawn", () => {
  const g = new T.BufferGeometry();
  g.setAttribute("position", new T.Float32BufferAttribute(new Float32Array(300), 3));
  g.setIndex(new T.Uint32BufferAttribute(new Uint32Array(100), 1));
  const map = new T.DataTexture(new Uint8Array(16 * 8 * 4), 16, 8);
  const material = new T.MeshBasicMaterial({ map });
  const root = new T.Group();
  root.add(new T.Mesh(g, material), new T.Mesh(g, material));
  expect(gpuBytes(root)).toBe(1200 + 400 + 16 * 8 * 4);
});

test("phones get a smaller budget than laptops, and every device a sane one", () => {
  const phone = gpuCap({ maxTouchPoints: 5, userAgent: "iPhone" });
  const laptop = gpuCap({ maxTouchPoints: 0, userAgent: "Mac", deviceMemory: 8 });
  expect(phone).toBeLessThan(laptop);
  expect(gpuCap({ deviceMemory: 0.5 })).toBe(384 * 1024 * 1024);
  expect(gpuCap({ deviceMemory: 64 })).toBe(1536 * 1024 * 1024);
});
