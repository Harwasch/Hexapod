import { act } from "react";
import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer, Mesh } from "three";
import { cutaway } from "../cutaway";
import { memory } from "../store";
import { agent, artifact, rulesAgent } from "./agent";

test("the versioned agent slot goes from empty to a model and back on removal", async () => {
  const state = memory();
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  host.append(canvas);
  const cut = cutaway();
  const apply = vi.spyOn(cut, "apply");
  const layer = agent({
    cutaway: cut,
    state,
    renderer: { domElement: canvas } as WebGLRenderer,
    camera: new PerspectiveCamera(),
    invalidate: vi.fn(),
    preview: vi.fn(),
    read: vi.fn(),
  });
  act(() => layer.frame?.(0));
  // Empty: no words, just the flag the chip reads.
  expect(host).toHaveTextContent("");
  expect(host.dataset.agentEmpty).toBe("true");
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
  expect(host.dataset.agentEmpty).toBe("false");
  const model = layer.group.getObjectByName("agent:model");
  expect(model?.children[0]).toBeInstanceOf(Mesh);
  // Both the solid model and its provenance outline must disappear together.
  const surface = model?.children[0] as Mesh;
  const applied = apply.mock.calls.map(([material]) => material);
  expect(applied).toContain(surface.material);
  expect(applied).toContain((surface.children[0] as Mesh).material);
  expect(model?.children[0]?.position.toArray()).toEqual([1, 2, 3]);
  state.apply({ op: "remove", version: 2, id: "agent:model", ms: 2 });
  act(() => layer.frame?.(2));
  expect(host.textContent).toBe("");
  expect(host.dataset.agentEmpty).toBe("true");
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

test("the rules-based worker's shapes stay hidden; agent-model commits show", () => {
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
    read: vi.fn().mockReturnValue(new Promise(() => undefined)),
  });
  const sensor = "045246d7-0965-4a2f-a877-0c33764a0907";
  const row = (id: string, layer: string, evidenceRefs: string[]) => ({
    id,
    layer,
    class: "wall",
    pose: [0, 0, 0, 0, 0, 0, 1],
    bounds: [0, 0, 0, 1, 2, 0.1],
    evidenceRefs,
    provenance: "observed" as const,
    createdAt: new Date(1).toISOString(),
    supersededAt: null,
  });
  // As the old worker wrote them to the Office place.
  const rules = [
    row("agent:shell:8", "agent/shell", [`${sensor}:1798042467527`]),
    row("agent:abbd3d9c-66b8-4763-81fa-b0d1826ec91c", "agent/big", [`${sensor}:1798042467527`]),
    row("agent:145428c3-1ced-4e19-942c-7287b0d72f0e", "agent/small", [
      "library/instances/1/145428c3-1ced-4e19-942c-7287b0d72f0e",
    ]),
    // The simulated demo's run of the same worker.
    row("agent:shell:7", "agent/shell", [`kf:${sensor}:1798049971173`]),
  ];
  // What the agent harness commits on the same layers.
  const harness = row("agent:model:desk", "agent/big", [
    "agent/triangles-v1",
    `kf:${sensor}:1798042467527`,
    "agent/version/3",
    "judge/lpips:0.361",
  ]);
  [...rules, harness].forEach((element, i) =>
    state.apply({ op: "upsert", ms: 1, version: i + 1, element: { ...element, version: i + 1 } }),
  );
  expect(rules.map(rulesAgent)).toEqual([true, true, true, true]);
  expect(rulesAgent(harness)).toBe(false);
  act(() => layer.frame?.(1));
  expect(layer.group.children.map((c) => c.name)).toEqual(["agent:model:desk"]);
  expect(host.dataset.agentEmpty).toBe("false");
});

test("a model commit never replays a retired proxy from the live delta buffer", () => {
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
  const sensor = "045246d7-0965-4a2f-a877-0c33764a0907";
  const row = {
    id: "agent:" + sensor,
    layer: "agent/big",
    class: "desk",
    pose: [0, 0, 0, 0, 0, 0, 1],
    bounds: [0, 0, 0, 1, 2, 1],
    evidenceRefs: [sensor + ":1"],
    provenance: "predicted" as const,
    version: 1,
    createdAt: new Date(1).toISOString(),
    supersededAt: null,
  };
  state.apply({ op: "upsert", ms: 1, version: 1, element: row });
  state.apply({
    op: "upsert",
    ms: 2,
    version: 2,
    element: { ...row, version: 2, provenance: "inferred", evidenceRefs: ["judge/score"] },
  });
  act(() => layer.frame?.(2));
  expect(host.dataset.agentBig).toBe("1");
  expect(host.dataset.agentProxies).toBe("0");
  expect(
    rulesAgent({ ...row, id: "agent:model:desk", evidenceRefs: ["kf:" + sensor + ":1"] }),
  ).toBe(false);
});
