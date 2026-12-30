import { expect, it } from "vitest";
import { sample } from "./cardFrame";
import { roomBounds, measurementDue } from "./expert/bounds";
import {
  BoxGeometry,
  Mesh,
  Group,
  BufferGeometry,
  InterleavedBuffer,
  InterleavedBufferAttribute,
  PerspectiveCamera,
  Vector3,
  Box3,
} from "three";
import { surfaceFrame } from "./surfaceFrame";
import { eye } from "./framing";

it("centres the actual surface at four fifths of the limiting dimension despite far stray pieces", () => {
  const points: Vector3[] = [];
  for (let i = 0; i <= 50; i++) {
    for (const x of [4, 9]) for (const y of [-1, 2]) points.push(new Vector3(x, y, 10 + i / 10));
    for (const z of [10, 15]) for (const y of [-1, 2]) points.push(new Vector3(4 + i / 10, y, z));
  }
  const strays = [new Vector3(-750, 15, 40), new Vector3(25, -220, 330), new Vector3(250, 5, -750)];
  for (const aspect of [1.1, 2.2]) {
    const frame = surfaceFrame([...points, ...strays], aspect)!;
    const camera = new PerspectiveCamera(44, aspect, 0.025, 150);
    camera.position.fromArray(eye(frame, 0.55, 0.5));
    camera.lookAt(new Vector3(...frame.target));
    camera.updateMatrixWorld();
    const box = new Box3().setFromPoints(points.map((p) => p.clone().project(camera)));
    const size = box.getSize(new Vector3()),
      centre = box.getCenter(new Vector3());
    expect(Math.max(size.x, size.y) / 2).toBeCloseTo(0.8, 2);
    expect(centre.x).toBeCloseTo(0, 2);
    expect(centre.y).toBeCloseTo(0, 2);
  }
});

it("uses metric positions from a packed scan without treating texture coordinates as points", () => {
  const positions = new InterleavedBuffer(
    new Uint16Array([0, 0, 0, 420, 65535, 0, 0, 310, 0, 65535, 0, 550]),
    4,
  );
  const geometry = new BufferGeometry().setAttribute(
    "position",
    new InterleavedBufferAttribute(positions, 3, 0, true),
  );
  const mesh = new Mesh(geometry);
  mesh.userData.pick = true;
  mesh.scale.set(5, 3, 1);
  mesh.position.set(-2, 0, 1);
  const model = new Group();
  model.name = "mesh-lod";
  model.add(mesh);
  let points: Vector3[] = [];
  const infer = roomBounds((rows) => {
    points = sample(rows);
  });
  infer({ Photo: { group: new Group().add(model) }, Mesh: { group: new Group() } });
  expect(points.map((p) => p.toArray())).toEqual([
    [-2, 0, 1],
    [3, 0, 1],
    [-2, 3, 1],
  ]);
});

it("gives the first live photo priority over framing, without starving a mesh-only scan", () => {
  const due = measurementDue();
  expect(due(0, false, false)).toBe(true); // stored place
  expect(due(50, true, false)).toBe(false);
  expect(due(1200, true, false)).toBe(false);
  expect(due(1250, true, true)).toBe(true);
  expect(due(1350, true, true)).toBe(false);
  expect(due(1750, true, true)).toBe(true);
  expect(due(1760, false, true)).toBe(true); // seek or final frame
  expect(due(2000, true, false)).toBe(false);
  expect(due(3500, true, false)).toBe(true);
});

it("measures Photo's own anchors without building the hidden wireframe or fitting depth grids", () => {
  const photo = new Group();
  const anchors = new Group();
  photo.userData.mesh = anchors;
  photo.add(anchors);
  const anchor = new Mesh(new BoxGeometry(4, 2, 3).deleteAttribute("uv"));
  anchor.userData.pick = true;
  anchor.position.y = 1;
  const depth = new Mesh(new BoxGeometry(80, 40, 30).deleteAttribute("uv"));
  depth.userData.pick = true;
  depth.userData.depthGrid = true;
  anchors.add(new Group().add(anchor), new Group().add(depth));
  let points: Vector3[] = [];
  const infer = roomBounds((rows) => {
    points = sample(rows);
  });
  const layers = { Photo: { group: photo }, Mesh: { group: new Group() } };
  infer(layers);
  expect(new Box3().setFromPoints(points).getSize(new Vector3()).toArray()).toEqual([4, 2, 3]);
  photo.visible = false;
  infer(layers);
  expect(points).toHaveLength(0);
});

it("keeps the scan above a desk when the built model has no ceiling", () => {
  const model = new Group();
  model.name = "mesh-lod";
  for (const [y, geometry] of [
    [0.8, new BoxGeometry(2, 0.1, 1)],
    [1.3, new BoxGeometry(0.1, 2.6, 4)],
  ] as const) {
    const mesh = new Mesh(geometry);
    mesh.userData.pick = true;
    mesh.position.y = y;
    model.add(mesh);
  }
  expect(
    roomBounds()({ Photo: { group: new Group().add(model) }, Mesh: { group: new Group() } })
      ?.ceiling,
  ).toBeNull();
});

it("leaves the existing view alone when the first live patch is a single triangle", () => {
  expect(
    surfaceFrame([new Vector3(-2, 0, 0), new Vector3(2, 0, 0), new Vector3(0, 0, -3)], 1.5),
  ).toBeNull();
});
