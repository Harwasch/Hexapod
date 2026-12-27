import { act } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer } from "three";
import { memory, type Element } from "../store";
import { agent } from "./agent";

function setup(extra: Partial<Element> & Record<string, unknown> = {}) {
  const state = memory();
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  host.append(canvas);
  document.body.append(host);
  const read = vi.fn(async (path: string) => {
    await Promise.resolve();
    if (path === "/agent") return { versions: [{ version: 1 }, { version: 2 }] };
    if (path.endsWith("/edits")) return { version: 3 };
    return {};
  });
  const layer = agent({
    state,
    renderer: { domElement: canvas } as WebGLRenderer,
    camera: new PerspectiveCamera(),
    invalidate: vi.fn(),
    preview: vi.fn(),
    read: read as never,
  });
  const chair = {
    id: "agent:model:chair",
    layer: "agent/big",
    class: "chair",
    pose: [0, 0, 0, 0, 0, 0, 1],
    bounds: [0, 0, 0, 1, 1, 1],
    parts: [{ pose: [2, 0.5, 0, 0, 0, 0, 1], size: [0.5, 1, 0.5], color: 0x888888 }],
    provenance: "inferred",
    evidenceRefs: ["kf:1"],
    version: 2,
    createdAt: new Date(2).toISOString(),
    supersededAt: null,
    ...extra,
  } as Element;
  state.load({
    scene: { name: "Home", id: "scene", version: 1, createdAt: new Date(0).toISOString() },
    elements: [chair],
    events: [],
    sensors: [],
  });
  layer.group.visible = true;
  act(() => layer.frame?.(3));
  return { layer, host, read, chair };
}

test("a saved edit from the server moves and hides the object as built", async () => {
  const { layer, host } = setup({
    provenance: "edited" as never,
    offset: [1, 0, 0, 0, 0, 0, 1],
    hidden: true,
  });
  const node = layer.group.getObjectByName("agent:model:chair");
  expect(node?.matrix.elements[12]).toBe(1);
  expect(node?.visible).toBe(false);
  expect(host.dataset.simHidden).toBe("1");
  await act(async () => {
    await layer.dispose?.();
  });
});

test("edit keys do nothing and send nothing without a selection", async () => {
  const { layer, host, read } = setup();
  const node = layer.group.getObjectByName("agent:model:chair");
  for (const key of ["h", "r", "Delete"])
    act(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key }));
    });
  expect(node?.visible).toBe(true);
  expect(node?.matrix.elements[12]).toBe(0);
  expect(host.querySelector(".sim-save")).toBeNull();
  expect(read).not.toHaveBeenCalled();
  await act(async () => {
    await layer.dispose?.();
  });
});
