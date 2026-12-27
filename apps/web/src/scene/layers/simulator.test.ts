import { act } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer } from "three";
import { memory, type Element } from "../store";
import { simulatorObjects } from "../simulator/objects";
import { withSandbox } from "../simulator/physics/manifest";
import { rotate } from "../simulator/physics/frame";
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
  return { layer, host, read, chair, state };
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

test("a held pose moves only its matching mesh, including on a seek", async () => {
  const box = { center: [3, 0.5, 0], size: [0.5, 1, 0.5], rotation: [0, 0, 0, 1] };
  const { layer, state, chair, read } = setup({ box, offset: [1, 0, 0, 0, 0, 0, 1] });
  const row: Element = {
    ...chair,
    layer: "live-objects",
    id: "live-object:chair",
    source: "live-object",
    version: 3,
    pose: [7, 0.5, -2, 0, Math.SQRT1_2, 0, Math.SQRT1_2],
    createdAt: new Date(10).toISOString(),
    livePose: {
      key: "chair",
      agentVersion: 1,
      elementVersion: chair.version,
      box,
      state: "unsure",
      confidence: 0,
      calibrationVersion: 1,
      solverVersion: "floor-v1",
      since: new Date(4).toISOString(),
      lastSeen: new Date(7).toISOString(),
    },
  };
  state.store.setState({ elements: [chair, row] });
  const node = layer.group.getObjectByName(chair.id)!;
  const centre = (ms: number) => {
    act(() => layer.frame?.(ms));
    return node.children[0]!.position.clone().applyMatrix4(node.matrix);
  };
  expect(centre(9).x).toBe(3);
  expect(centre(10).x).toBeCloseTo(7);
  expect(centre(90000000).z).toBeCloseTo(-2);
  expect(layer.group.children).toHaveLength(1);
  const snapshot = simulatorObjects();
  const seed = (version: number) =>
    withSandbox(
      {
        version: 1,
        up: "z",
        units: "m",
        shell: [],
        objects: [
          {
            id: chair.id,
            version,
            movable: true,
            mass: 1,
            friction: 0.5,
            parts: [],
          },
        ],
      },
      snapshot,
    ).poses.get(chair.id)!;
  const body = seed(2);
  // As-built centre [2,0.5,0] goes to [7,0.5,-2] in scene metres.
  const point = rotate(body.quat, [2, 0, 0.5]);
  [7, 2, 0.5].forEach((v, i) => expect(point[i]! + body.pos[i]!).toBeCloseTo(v));
  expect(seed(1).pos[0]).toBe(1);
  expect(snapshot[0]?.offset?.[0]).toBe(1);
  centre(9);
  expect(simulatorObjects()[0]?.liveOffset).toBeUndefined();
  expect(seed(2)).toEqual(body);
  state.store.setState({ elements: [{ ...chair, version: 4 }, row] });
  act(() => layer.frame?.(12));
  expect(layer.group.getObjectByName(chair.id)?.matrix.elements[12]).toBe(1);
  expect(read).not.toHaveBeenCalled();
  await act(async () => {
    await layer.dispose?.();
  });
});
