import * as T from "three";
import { afterEach, expect, test, vi } from "vitest";
import type { Context } from "../layers/layer";
import { memory, type Element } from "../store";
import { FAINT, placeOverlay } from "./overlay";
import type { PlaceScene, Scan } from "./pose";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const identity = [0, 0, 0, 0, 0, 0, 1];
function fixture(placement: PlaceScene["placement"]) {
  const state = memory();
  const element = (id: string, pose: number[], supersededAt: string | null = null) =>
    ({
      id,
      version: 1,
      class: "chunk",
      layer: "mesh",
      createdAt: "2026-12-25T10:00:00Z",
      supersededAt,
      pose,
      bounds: [0, 0, 0, 1, 1, 1],
      provenance: "observed",
      evidenceRefs: [],
    }) as Element;
  const rows = [
    element("mesh:s2:1", [1, 0, 0, 0, 0, 0, 1]),
    element("mesh:s1:1", [5, 0, 0, 0, 0, 0, 1]),
  ];
  state.load({
    scene: { id: "p", name: "P", createdAt: "2026-12-25T09:00:00Z", version: 3 },
    sensors: [],
    elements: rows,
    events: [],
  });
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  host.append(canvas);
  const invalidate = vi.fn();
  const camera = new T.PerspectiveCamera();
  const surface = new T.Group();
  const node = (pose: number[]) => {
    const mesh = new T.Mesh(new T.BufferGeometry(), new T.MeshStandardMaterial());
    mesh.position.fromArray(pose);
    surface.add(mesh);
    return mesh;
  };
  const other = node([1, 0, 0]);
  const main = node([5, 0, 0]);
  const overlay = placeOverlay(
    { camera, renderer: { domElement: canvas }, state, invalidate } as unknown as Context,
    () => [surface],
  );
  const scan = (id: string, sensorId: string, pose: number[]) =>
    ({ id, sensorId, pose, startedAt: "2026-12-25T10:00:00Z" }) as Scan;
  overlay.scenes([
    {
      sceneGroup: "g1",
      main: true,
      placement: "locked",
      uncertaintyM: null,
      uncertaintyDeg: null,
      scans: [scan("a", "s1", identity)],
    },
    {
      sceneGroup: "g2",
      main: false,
      placement,
      uncertaintyM: 1.5,
      uncertaintyDeg: 20,
      scans: [scan("b", "s2", identity)],
    },
  ]);
  return { overlay, host, other, main, invalidate, state, element, surface };
}

test("an approximate scene draws faint with a ring sized by its uncertainty", () => {
  const { overlay, host, other, main } = fixture("approximate");
  overlay.frame?.(Infinity);
  expect(host.dataset.placeFaint).toBe("1");
  expect(host.dataset.placeRings).toBe("1");
  expect((other.material as T.Material).opacity).toBe(FAINT);
  expect((other.material as T.Material).transparent).toBe(true);
  expect((main.material as T.Material).opacity).toBe(1);
  const ring = overlay.group.children[0]!;
  const edge = ring.getObjectByName("edge") as T.Mesh;
  edge.geometry.computeBoundingSphere();
  expect(edge.geometry.boundingSphere!.radius).toBeCloseTo(1.5);
  // Measured into place: full strength again.
  overlay.scenes([]);
  overlay.frame?.(Infinity);
  expect((other.material as T.Material).opacity).toBe(1);
  expect((other.material as T.Material).transparent).toBe(false);
  expect(host.dataset.placeRings).toBe("0");
});

test("a placed scene slides over 600 ms, then holds where the server put it", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  const { overlay, host, other, invalidate } = fixture("hand");
  let now = 1000;
  vi.spyOn(performance, "now").mockImplementation(() => now);
  overlay.slide(
    [{ scanId: "b", from: { pose: identity }, to: { pose: [2, 0, 0, 0, 0, 0, 1] } }],
    true,
  );
  overlay.frame?.(Infinity);
  expect(other.position.x).toBeCloseTo(1);
  now += 300;
  invalidate.mockClear();
  overlay.frame?.(Infinity);
  expect(other.position.x).toBeCloseTo(2);
  expect(host.dataset.placeMoving).toBe("1");
  expect(invalidate).toHaveBeenCalled();
  now += 400;
  overlay.frame?.(Infinity);
  expect(other.position.x).toBeCloseTo(3);
  expect(host.dataset.placeMoving).toBe("0");
  expect(host.dataset.placeSlides).toBe("1");
});

test("reduced motion places at once; a dragged scene follows the hand pose", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const { overlay, other } = fixture("approximate");
  overlay.slide(
    [{ scanId: "b", from: { pose: identity }, to: { pose: [2, 0, 0, 0, 0, 0, 1] } }],
    true,
  );
  overlay.frame?.(Infinity);
  expect(other.position.x).toBeCloseTo(3);
  overlay.preview("g2", { x: 0, y: 0, z: -1, yaw: Math.PI / 2 });
  overlay.frame?.(Infinity);
  // The node one metre along +X of the origin turns to -Z... then shifts to z = -1.
  expect(other.position.x).toBeCloseTo(0);
  expect(other.position.z).toBeCloseTo(-2);
  overlay.preview("g2", null);
  overlay.frame?.(Infinity);
  expect(other.position.x).toBeCloseTo(1);
  expect(overlay.ground("g2")).toMatchObject({ x: 0, z: 0 });
});

test("after a scene-placed event, the moved rows are drawn from the old pose and slide on", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const { overlay, other, state, element } = fixture("relocalized");
  // The rows the batch moved arrive before its event: old superseded, new current at x 3.
  state.load({
    scene: { id: "p", name: "P", createdAt: "2026-12-25T09:00:00Z", version: 5 },
    sensors: [],
    elements: [
      element("mesh:s2:1", [1, 0, 0, 0, 0, 0, 1], "2026-12-25T10:01:00Z"),
      { ...element("mesh:s2:1", [3, 0, 0, 0, 0, 0, 1]), version: 4 },
    ],
    events: [],
  });
  overlay.slide([{ scanId: "b", from: { pose: identity }, to: { pose: [2, 0, 0, 0, 0, 0, 1] } }]);
  overlay.frame?.(Infinity);
  // The layer's old node goes to the new place; a new node at x 3 stays.
  expect(other.position.x).toBeCloseTo(3);
});

test("the Real view's skinned groups move and fade too, through their shader's alpha", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const { overlay, surface, host } = fixture("approximate");
  // Real nests its posed groups under the Photo layer's `userData.mesh`.
  const real = new T.Group();
  surface.userData.mesh = real;
  surface.add(real);
  const node = new T.Group();
  node.position.set(1, 0, 0);
  const material = new T.ShaderMaterial({
    fragmentShader: "void main() {\n  gl_FragColor = vec4(vec3(1.0), 1.0);\n}",
  });
  material.customProgramCacheKey = () => "real-projected";
  node.add(new T.Mesh(new T.BufferGeometry(), material));
  real.add(node);
  overlay.frame?.(Infinity);
  expect(host.dataset.placeFaint).toBe("2");
  expect(material.transparent).toBe(true);
  expect(material.fragmentShader).toContain("gl_FragColor = vec4(vec3(1.0), placeOpacity);");
  expect(material.customProgramCacheKey()).toBe("real-projected-place-faint");
  overlay.slide(
    [{ scanId: "b", from: { pose: identity }, to: { pose: [2, 0, 0, 0, 0, 0, 1] } }],
    true,
  );
  overlay.frame?.(Infinity);
  expect(node.position.x).toBeCloseTo(3);
  overlay.scenes([]);
  overlay.frame?.(Infinity);
  expect(material.fragmentShader).not.toContain("placeOpacity");
  expect(material.customProgramCacheKey()).toBe("real-projected");
  expect(material.transparent).toBe(false);
});
