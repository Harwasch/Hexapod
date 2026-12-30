import { act } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer, Mesh } from "three";
import { cutaway } from "../cutaway";
import { memory, type Element } from "../store";
import { agent, triangles } from "./agent";

test("only committed harness objects appear in live and historical snapshots", async () => {
  const state = memory();
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  host.append(canvas);
  const preview = vi.fn();
  const cut = cutaway();
  const apply = vi.spyOn(cut, "apply");
  const layer = agent({
    cutaway: cut,
    state,
    renderer: { domElement: canvas } as WebGLRenderer,
    camera: new PerspectiveCamera(),
    invalidate: vi.fn(),
    preview,
    read: vi.fn(),
  });
  const wall: Element = {
    id: "agent:model:wall",
    layer: "agent/shell",
    class: "wall",
    pose: [0, 0, 0, 0, 0, 0, 1],
    bounds: [0, 0, 0, 2, 3, 4],
    parts: [{ pose: [1, 2, 3, 0, 0, 0, 1], size: [1, 1, 1], color: 0xff8800 }],
    provenance: "inferred",
    evidenceRefs: ["kf:1"],
    version: 2,
    createdAt: new Date(2).toISOString(),
    supersededAt: null,
  };
  const legacy: Element[] = [
    { ...wall, id: "agent:model", layer: "agent", class: "glb" },
    { ...wall, id: "agent:shell:1" },
    { ...wall, id: "agent:abbd3d9c-66b8-4763-81fa-b0d1826ec91c", layer: "agent/big" },
    { ...wall, id: "agent:seat", layer: "agent/big", evidenceRefs: ["change:1", "judge/score"] },
    { ...wall, id: "library:seat", layer: "library/big" },
    { ...wall, id: "agent:model:fake", provenance: "predicted" },
    { ...wall, id: "other", layer: "agent/small", evidenceRefs: ["agent/photo-v1"] },
  ];
  const snapshot = {
    scene: { name: "Home", id: "scene", version: 1, createdAt: new Date(0).toISOString() },
    elements: legacy,
    events: [],
    sensors: [],
  };
  state.load(snapshot);
  layer.group.visible = false;
  act(() => layer.frame?.(3));
  expect(host.dataset.agentEmpty).toBe("true");
  layer.group.visible = true;
  act(() => layer.frame?.(3));
  expect(layer.group.children).toHaveLength(0);
  expect(host.dataset.agentCommitted).toBe("0");
  expect(host.querySelector('[aria-label="Nudge"]')).toBeNull();
  expect(preview).not.toHaveBeenCalled();
  state.load({
    ...snapshot,
    scene: { ...snapshot.scene, version: 2 },
    elements: [...legacy, wall],
  });
  act(() => layer.frame?.(4));
  expect(host.dataset.agentCommitted).toBe("1");
  expect(host.dataset.agentEmpty).toBe("false");
  expect(host.dataset.agentShell).toBe("1");
  expect(host.dataset.agentBig).toBe("0");
  const model = layer.group.getObjectByName(wall.id);
  expect(model?.children[0]).toBeInstanceOf(Mesh);
  expect(model?.children[0]?.position.toArray()).toEqual([1, 2, 3]);
  const rows = layer.modelSurface?.();
  expect(rows).toHaveLength(1);
  expect(rows?.[0]?.matrix?.elements.slice(12, 15)).toEqual([1, 2, 3]);
  expect(rows?.[0]?.position).toBe((model?.children[0] as Mesh).geometry.getAttribute("position"));
  act(() => layer.frame?.(4));
  expect(layer.modelSurface?.()).toBe(rows);
  expect(apply).toHaveBeenCalledWith((model?.children[0] as Mesh).material);
  state.store.setState({ review: snapshot });
  act(() => layer.frame?.(3));
  expect(layer.group.children).toHaveLength(0);
  expect(host.dataset.agentCommitted).toBe("0");
  expect(host.dataset.agentEmpty).toBe("true");
  expect(layer.modelSurface?.()).toHaveLength(0);
  await act(async () => {
    await layer.dispose?.();
  });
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
