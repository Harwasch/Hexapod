import { act, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer, Mesh } from "three";
import { memory } from "../store";
import { agent, artifact, triangles } from "./agent";

test("the versioned agent slot goes from empty to a model and back on removal", async () => {
  const state = memory();
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  host.append(canvas);
  const invalidate = vi.fn();
  const layer = agent({
    state,
    renderer: { domElement: canvas } as WebGLRenderer,
    camera: new PerspectiveCamera(),
    invalidate,
    preview: vi.fn().mockRejectedValue(new Error("Offline")),
    read: vi.fn(),
  });
  act(() => layer.frame?.(0));
  expect(host).toHaveTextContent("No agent model yet");
  expect(host.querySelector("summary")).toHaveTextContent("Agent");
  expect(host.querySelector('[aria-label="Nudge"]')).not.toBeNull();
  state.apply({
    op: "upsert",
    ms: 1,
    version: 1,
    element: {
      id: "agent:model",
      layer: "agent",
      class: "scene",
      pose: [0, 0, 0, 0, 0, 0, 1],
      parts: [{ pose: [1, 2, 3, 0, 0, 0, 1], size: [1, 1, 1], color: 0xff8800 }],
      bounds: [0, 0, 0, 2, 3, 4],
      evidenceRefs: [],
      version: 1,
      provenance: "inferred",
      createdAt: new Date(1).toISOString(),
      supersededAt: null,
    },
  });
  act(() => layer.frame?.(1));
  const model = layer.group.getObjectByName("agent:model");
  expect(model?.children[0]).toBeInstanceOf(Mesh);
  expect(model?.children[0]?.children[0]?.type).toBe("LineSegments");
  expect(model?.children[0]?.position.toArray()).toEqual([1, 2, 3]);
  expect(host.dataset.agentModel).toBe("1");
  const original = state.at(1).elements[0];
  if (!original) throw Error("Missing model");
  state.apply({
    op: "upsert",
    ms: 2,
    version: 2,
    element: {
      ...original,
      id: "agent:model:wall",
      layer: "agent/shell",
      version: 2,
      createdAt: new Date(2).toISOString(),
    },
  });
  act(() => layer.frame?.(2));
  expect(host.querySelector("summary")).toHaveTextContent("2");
  expect(host.dataset.agentCommitted).toBe("1");
  state.apply({ op: "remove", version: 3, id: "agent:model", ms: 3 });
  act(() => layer.frame?.(3));
  expect(host.dataset.agentModel).toBe("0");
  expect(host).not.toHaveTextContent("No agent model yet");
  state.apply({
    op: "upsert",
    ms: 4,
    version: 4,
    element: {
      ...original,
      class: "glb",
      version: 4,
      createdAt: new Date(4).toISOString(),
    },
  });
  invalidate.mockClear();
  act(() => layer.frame?.(4));
  expect(host).toHaveTextContent("Loading model…");
  await waitFor(() => expect(invalidate).toHaveBeenCalled());
  act(() => layer.frame?.(4));
  expect(host).toHaveTextContent("Model unavailable");
  expect(host.querySelector("summary")).toHaveTextContent("1");
  expect(host.querySelector('[aria-label="Nudge"]')).not.toBeNull();
  state.apply({ op: "remove", version: 5, id: "agent:model", ms: 5 });
  state.apply({ op: "remove", version: 6, id: "agent:model:wall", ms: 6 });
  act(() => layer.frame?.(6));
  expect(host).toHaveTextContent("No agent model yet");
  expect(layer.group.children).toHaveLength(0);
  await act(async () => {
    await layer.dispose?.();
  });
});

test("a self-contained glTF scene uses the imported geometry", async () => {
  const description = {
    asset: { version: "2.0" },
    scene: 0,
    scenes: [{ nodes: [0] }],
    nodes: [{ mesh: 0 }],
    meshes: [{ primitives: [{ attributes: { POSITION: 0 } }] }],
    accessors: [{ componentType: 5126, type: "VEC3", count: 3, min: [0, 0, 0], max: [0, 0, 0] }],
  };
  const model = await artifact(
    "gltf",
    new TextEncoder().encode(JSON.stringify(description)).buffer,
  );
  expect(model.children[0]).toBeInstanceOf(Mesh);
});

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
