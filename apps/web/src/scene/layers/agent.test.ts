import { act } from "react";
import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer, Mesh } from "three";
import { memory } from "../store";
import { agent, artifact } from "./agent";

test("the versioned agent slot goes from empty to a model and back on removal", async () => {
  const state = memory();
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  host.append(canvas);
  const layer = agent({
    state,
    renderer: { domElement: canvas } as WebGLRenderer,
    camera: new PerspectiveCamera(),
    invalidate: vi.fn(),
    preview: vi.fn(),
    read: vi.fn(),
  });
  act(() => layer.frame?.(0));
  expect(host).toHaveTextContent("No agent model yet");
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
  expect(model?.children[0]?.position.toArray()).toEqual([1, 2, 3]);
  state.apply({ op: "remove", version: 2, id: "agent:model", ms: 2 });
  act(() => layer.frame?.(2));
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
