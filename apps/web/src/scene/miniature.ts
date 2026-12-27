import * as T from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { read, sceneBase, sceneHeaders } from "./api";
import { cutaway, fit } from "./cutaway";
import { lodRows, unlit } from "./layers/meshLod";
import { isManifest, meshBundle } from "./lod";
import type { Snapshot } from "./store";
import { corner, sample } from "./viewpoint";

/** Longest edge of the picture, px. */
const SIZE = 1200;
/** Outside the largest piece, a piece this small beside it is scan noise (share of its area). */
const FAR = 0.02;
/** Inside it, only specks are noise, m². */
const SPECK = 0.05;
/** Corners this close belong to one piece, m. */
const WELD = 0.03;

async function bytes(id: string, path: string, signal: AbortSignal) {
  const remote = /^(https?:)?\/\//.test(path);
  const own = path.replace(/^\/api\/v1\/scenes\/[^/]+(?=\/previews\/)/, "");
  const response = remote
    ? await fetch(path, { signal })
    : await fetch(sceneBase(id) + own, { signal, headers: sceneHeaders() });
  if (!response.ok) throw Error("Mesh unavailable");
  return response.arrayBuffer();
}

/** The scan's textured coarse level, or its plain shape, or null before either exists. */
async function load(id: string, signal: AbortSignal) {
  const root = new T.Group();
  const snapshot = await read<Snapshot>(sceneBase(id) + "/snapshot", signal);
  const rows = lodRows(snapshot.elements.filter((e) => !e.supersededAt));
  const coarse = Math.min(...rows.map((row) => row.lod));
  const loader = new GLTFLoader();
  for (const row of rows) {
    if (row.lod !== coarse) continue;
    const node = (await loader.parseAsync(await bytes(id, row.url, signal), "")).scene;
    unlit(node, 0);
    const pose = row.element.pose as readonly number[] | undefined;
    if (pose?.length === 7) {
      node.position.fromArray(pose);
      node.quaternion.fromArray(pose, 3).normalize();
    }
    root.add(node);
  }
  if (root.children.length) return root;
  const manifest = await read<unknown>(sceneBase(id) + "/lod", signal);
  const level = isManifest(manifest) && manifest.mesh.toSorted((a, b) => a.level - b.level)[0];
  if (!level) return null;
  for (const chunk of meshBundle(await bytes(id, level.path, signal))) {
    const geometry = new T.BufferGeometry();
    geometry.setAttribute("position", new T.Float32BufferAttribute(chunk.values, 3));
    geometry.setIndex(chunk.indices);
    const material = new T.MeshStandardMaterial({
      color: 0xf4f1ea,
      side: T.DoubleSide,
      flatShading: true,
      roughness: 0.9,
    });
    root.add(new T.Mesh(geometry, material));
  }
  return root.children.length ? root : null;
}

export interface Solid {
  /** World-space corners, nine numbers per triangle. */
  corners: Float32Array;
  geometry: T.BufferGeometry;
}

function solid(mesh: T.Mesh): Solid {
  const { geometry } = mesh;
  const position = geometry.getAttribute("position");
  const { index } = geometry;
  const count = Math.floor((index ? index.count : position.count) / 3) * 3;
  const corners = new Float32Array(count * 3);
  const v = new T.Vector3();
  for (let i = 0; i < count; i++) {
    v.fromBufferAttribute(position, index ? index.getX(i) : i).applyMatrix4(mesh.matrixWorld);
    v.toArray(corners, i * 3);
  }
  return { corners, geometry };
}

/** Which triangles belong to a piece worth showing: the room, not the crumbs around it. */
export function pieces(solids: readonly Pick<Solid, "corners">[]) {
  const parent: number[] = [];
  const up = (i: number) => parent[i] ?? i;
  const find = (i: number) => {
    let root = i;
    while (up(root) !== root) root = up(root);
    for (let at = i; at !== root;) {
      const next = up(at);
      parent[at] = root;
      at = next;
    }
    return root;
  };
  const cells = new Map<string, number>();
  const area: number[] = [];
  const [a, b, c] = [new T.Vector3(), new T.Vector3(), new T.Vector3()];
  const owner = solids.map(({ corners }) => {
    const owners = new Int32Array(corners.length / 9);
    for (let t = 0; t < owners.length; t++) {
      let first = -1;
      for (let j = 0; j < 3; j++) {
        const at = t * 9 + j * 3;
        const key = [0, 1, 2].map((k) => Math.round((corners[at + k] ?? 0) / WELD)).join();
        let cell = cells.get(key);
        if (cell === undefined) {
          cell = parent.push(parent.length) - 1;
          area.push(0);
          cells.set(key, cell);
        }
        if (first < 0) first = cell;
        else parent[find(cell)] = find(first);
      }
      owners[t] = first;
      a.fromArray(corners, t * 9);
      b.fromArray(corners, t * 9 + 3).sub(a);
      c.fromArray(corners, t * 9 + 6).sub(a);
      area[first] = (area[first] ?? 0) + b.cross(c).length() / 2;
    }
    return owners;
  });
  const total = new Map<number, number>();
  area.forEach((value, cell) => {
    const root = find(cell);
    total.set(root, (total.get(root) ?? 0) + value);
  });
  let main = -1;
  for (const [root, value] of total) if (value > (total.get(main) ?? 0)) main = root;
  const room = new T.Box3();
  const each = (visit: (root: number, at: T.Vector3) => void) => {
    solids.forEach(({ corners }, s) => {
      owner[s]?.forEach((cell, t) => visit(find(cell), a.fromArray(corners, t * 9)));
    });
  };
  each((root, at) => {
    if (root === main) room.expandByPoint(at);
  });
  const outside = new Set<number>();
  each((root, at) => {
    if (!room.containsPoint(at)) outside.add(root);
  });
  const far = FAR * (total.get(main) ?? 0);
  const keep = new Set(
    [...total].filter(([root, v]) => v >= (outside.has(root) ? far : SPECK)).map(([root]) => root),
  );
  if (main >= 0) keep.add(main);
  return owner.map((owners) => Array.from(owners, (cell) => keep.has(find(cell))));
}

function dispose(root: T.Object3D) {
  root.traverse((node) => {
    if (!(node instanceof T.Mesh)) return;
    (node.geometry as T.BufferGeometry).dispose();
    const material = node.material as T.MeshBasicMaterial;
    material.map?.dispose();
    material.dispose();
  });
}

/** Draw a place cut open, seen from the corner that shows the most of it. */
export async function drawMiniature(id: string, signal: AbortSignal): Promise<Blob | null> {
  const root = await load(id, signal);
  if (!root) return null;
  const cut = cutaway();
  let renderer: T.WebGLRenderer | undefined;
  try {
    root.updateMatrixWorld(true);
    const solids: Solid[] = [];
    root.traverse((node) => {
      if (!(node instanceof T.Mesh)) return;
      solids.push(solid(node as T.Mesh));
      cut.apply(node.material as T.Material);
    });
    const keep = pieces(solids);
    const box = new T.Box3();
    const v = new T.Vector3();
    solids.forEach(({ corners, geometry }, s) => {
      const kept: number[] = [];
      keep[s]?.forEach((yes, t) => {
        if (!yes) return;
        for (let j = 0; j < 3; j++) {
          const i = t * 3 + j;
          kept.push(geometry.index ? geometry.index.getX(i) : i);
          box.expandByPoint(v.fromArray(corners, i * 3));
        }
      });
      geometry.setIndex(kept);
    });
    if (box.isEmpty()) return null;
    const room = fit(
      solids.map(({ corners }) => ({ position: corners })),
      box,
    );
    const centre = box.getCenter(new T.Vector3());
    const reach = box.getSize(v).length() * 2 + 1;
    const kept = solids.map(({ corners }, s) => ({
      position: corners.filter((_, i) => keep[s]?.[Math.floor(i / 9)]),
    }));
    const { direction, shown } = corner(sample(kept), room);
    if (!shown.length) return null;
    const eye = direction.clone().multiplyScalar(reach).add(centre);
    const camera = new T.OrthographicCamera();
    camera.position.copy(eye);
    camera.lookAt(centre);
    camera.updateMatrixWorld();
    const frame = new T.Box3();
    for (const at of shown) frame.expandByPoint(at.applyMatrix4(camera.matrixWorldInverse));
    const size = frame.getSize(new T.Vector3());
    const pad = Math.max(size.x, size.y) * 0.02;
    camera.left = frame.min.x - pad;
    camera.right = frame.max.x + pad;
    camera.bottom = frame.min.y - pad;
    camera.top = frame.max.y + pad;
    camera.near = 0.01;
    camera.far = reach * 3;
    camera.updateProjectionMatrix();
    cut.update(true, eye, room);

    const width = camera.right - camera.left;
    const height = camera.top - camera.bottom;
    const scale = SIZE / Math.max(width, height);
    renderer = new T.WebGLRenderer({ alpha: true, antialias: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(1);
    renderer.setSize(
      Math.max(1, Math.round(width * scale)),
      Math.max(1, Math.round(height * scale)),
    );
    const scene = new T.Scene();
    const sun = new T.DirectionalLight(0xfff6e4, 1.9);
    sun.position
      .copy(eye)
      .sub(centre)
      .applyAxisAngle(new T.Vector3(0, 1, 0), 0.7);
    scene.add(root, sun, new T.HemisphereLight(0xffffff, 0xd8cdbd, 1.7));
    renderer.render(scene, camera);
    signal.throwIfAborted();
    const canvas = renderer.domElement;
    return await new Promise((done) => canvas.toBlob(done, "image/webp", 0.9));
  } finally {
    dispose(root);
    renderer?.dispose();
    // Phones allow only a few GPU contexts: hand this one back now.
    renderer?.forceContextLoss();
  }
}
