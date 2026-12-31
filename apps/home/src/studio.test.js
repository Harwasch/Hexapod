import { it, expect, vi } from "vitest";
import { prepareStudio, studioDraw, studioReady } from "./studio.js";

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

it("declines the whole assembly when the light probe would exceed the texture limit", async () => {
  const gl = {
    getExtension: () => true,
    getProgramParameter: () => true,
    MAX_TEXTURE_SIZE: 3379,
    getParameter: vi.fn(() => 512),
  };
  const kit = { E: { gl, prog: () => ({ p: {} }) } };
  studioDraw(kit, "phone", {}, [], {});
  await Promise.resolve();
  expect(gl.getParameter).toHaveBeenCalledWith(gl.MAX_TEXTURE_SIZE);
  expect(studioReady(kit, "phone")).toBe(false);
});

it("doesn't start a queued upgrade after its tile scrolls away", async () => {
  const gl = { getExtension: vi.fn(() => null) };
  const kit = { E: { gl } };
  const settled = vi.fn();
  const options = { tile: true, near: () => false, settled };
  studioDraw(kit, "air", {}, [], options);
  await Promise.resolve();
  expect(gl.getExtension).not.toHaveBeenCalled();
  expect(settled).toHaveBeenCalledOnce();
  studioDraw(kit, "air", {}, [], { ...options, near: () => true });
  await Promise.resolve();
  expect(gl.getExtension).toHaveBeenCalledOnce();
});

it("releases the poster to the original kit if the studio path is unavailable", async () => {
  const gl = { getExtension: vi.fn(() => null) };
  const kit = { E: { gl } };
  await expect(prepareStudio(kit, "drone")).resolves.toBeUndefined();
  expect(studioReady(kit, "drone")).toBe(false);
  expect(studioDraw(kit, "drone", {}, [], {})).toBeFalsy();
  expect(gl.getExtension).toHaveBeenCalledOnce();
});
