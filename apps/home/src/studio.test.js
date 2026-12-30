import { it, expect, vi } from "vitest";
import { studioDraw, studioReady } from "./studio.js";

it("keeps the original draw path without derivatives and does not retry per frame", async () => {
  const gl = { getExtension: vi.fn(() => null) };
  const kit = { E: { gl, prog: vi.fn() } };
  for (let i = 0; i < 2; i++) {
    expect(studioDraw(kit, "camera", {}, [], {})).toBeFalsy();
    await Promise.resolve();
    expect(studioReady(kit, "camera")).toBe(false);
  }
  expect(gl.getExtension).toHaveBeenCalledTimes(1);
  expect(kit.E.prog).not.toHaveBeenCalled();
});

it("leaves a failed program link on the old path before requesting maps", async () => {
  const gl = { getExtension: () => true, getProgramParameter: () => false };
  const kit = { E: { gl, prog: () => ({ p: {} }) } };
  studioDraw(kit, "lidar", {}, [], {});
  await Promise.resolve();
  expect(studioReady(kit, "lidar")).toBe(false);
});
