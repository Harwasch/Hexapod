import { expect, test, vi } from "vitest";
import { PerspectiveCamera, type WebGLRenderer, LineSegments } from "three";
import { encode } from "@twin/live";
import { memory, type Element } from "../store";
import { cameras } from "./cameras";
import { mesh } from "./mesh";
import { live } from "./live";

function fixture() {
  const state = memory();
  const preview = vi.fn(() =>
    Promise.resolve(
      encode({
        kind: "add",
        anchor: 1,
        color: 0,
        ms: 1,
        values: [0, 0, 0, 1, 0, 0, 0, 1, 0],
        indices: [0, 1, 2],
      }).slice().buffer,
    ),
  );
  const context = {
    state,
    preview,
    invalidate: vi.fn(),
    read: vi.fn(),
    camera: new PerspectiveCamera(),
    renderer: { domElement: document.createElement("canvas") } as WebGLRenderer,
  };
  const push = (version: number, id: string, layer = "photo") => {
    const element: Element = {
      id,
      version,
      pose: [version, 0, 0, 0, 0, 0, 1],
      class: layer === "photo" ? "keyframe" : "chunk",
      layer,
      bounds: [],
      createdAt: new Date(version).toISOString(),
      supersededAt: null,
      provenance: "observed",
      evidenceRefs: [],
    };
    state.apply({ version, op: "upsert", ms: version, element });
  };
  return { state, context, push };
}

test("each recorded pose has a frustum and paths never jump between phones", () => {
  const { context, push } = fixture();
  const layer = cameras(context);
  push(1, "kf:a:0");
  push(2, "kf:b:0");
  push(3, "kf:a:1");
  layer.frame?.(3);
  expect(layer.group.userData.keyframes).toBe(3);
  const lines = layer.group.children.find((child) => child instanceof LineSegments) as LineSegments;
  expect(lines?.geometry.getAttribute("position").count).toBe(3 * 16 + 2);
  layer.frame?.(2);
  expect(lines?.geometry.getAttribute("position").count).toBe(2 * 16);
  void layer.dispose?.();
});
test("saved chunks survive late join and are removed by revisions", async () => {
  const { context, push, state } = fixture();
  const layer = mesh(context);
  push(1, "mesh:a:1", "mesh");
  layer.frame?.(1);
  await vi.waitFor(() => expect(layer.group.children).toHaveLength(1));
  state.apply({ op: "remove", id: "mesh:a:1", version: 2, ms: 2 });
  layer.frame?.(2);
  expect(layer.group.children).toHaveLength(0);
  void layer.dispose?.();
});
test("Live follows the publishing camera even with Cameras off", () => {
  const { context } = fixture();
  const layer = live(context);
  layer.packet?.("p", { kind: "pose", values: [2, 0, 1, 0, 0, 0, 1], ms: 1 }, 0xffb400);
  expect(layer.group.getObjectByName("live:p")?.position.x).toBe(2);
  layer.leave?.("p");
  expect(layer.group.getObjectByName("live:p")).toBeUndefined();
  void layer.dispose?.();
});

test("Mesh recovers triangles from a full-size saved LiDAR grid in camera coordinates", async () => {
  const { context, push } = fixture();
  const data = new ArrayBuffer(24 + 2 * 160 * 120 + 1);
  const view = new DataView(data);
  view.setUint32(0, 0x54324b46);
  view.setUint16(4, 160, true);
  view.setUint16(6, 120, true);
  [1, 1, 0.5, 0.5].forEach((v, i) => view.setFloat32(8 + 4 * i, v, true));
  [0, 1, 160].forEach((i) => view.setUint16(24 + 2 * i, 2000, true));
  context.preview.mockResolvedValue(data);
  const layer = mesh(context);
  push(1, "kf:a:1");
  layer.frame?.(1);
  await vi.waitFor(() => expect(layer.group.children[0]?.position.x).toBe(1));
  void layer.dispose?.();
});
