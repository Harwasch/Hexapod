import { expect, test } from "vitest";
import { triangles } from "./agent";

test("agent triangle previews preserve scene axes and decode RGB8", () => {
  const bytes = new ArrayBuffer(48);
  const view = new DataView(bytes);
  view.setFloat32(4, -3.5, true);
  view.setUint8(12, 255);
  const mesh = triangles(bytes);
  expect(mesh.geometry.getAttribute("position").getY(0)).toBe(-3.5);
  expect(mesh.geometry.getAttribute("color").getX(0)).toBe(1);
  expect(() => triangles(bytes.slice(1))).toThrow();
  view.setFloat32(0, NaN, true);
  expect(() => triangles(bytes)).toThrow();
});
