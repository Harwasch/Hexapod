import * as T from "three";
import { paint, createCanvas, context2D } from "./cardPaint";
import type { CardJob } from "./cardModel";
import { coherent, openRoof, corner, pieces, sample, solid, type Solid } from "./cardFrame";
import { CEILING_BAND, cutaway, fit } from "./cutaway";
import { agentPhoto } from "./layers/agentPhoto";
import { readGlb } from "./layers/glb";
import { lodRows, release, unlit } from "./layers/meshLod";
import { meshBundle } from "./lod";
import { matrix, valid } from "./simulator/pose";

/** A card is 768 px wide: larger pages only cost a phone its memory. */
const PAGE = 2048;

// The triangles-v1 decoder in layers/agent belongs to the DOM-based editor.
// Read the same XYZ + sRGB records here without importing React into the worker.
function triangles(data: ArrayBuffer) {
  if (!data.byteLength || data.byteLength % 48) throw Error("Invalid model");
  const bytes = new DataView(data);
  const vertices = new Float32Array((data.byteLength / 16) * 3);
  const colors = new Float32Array(vertices.length);
  const tint = new T.Color();
  for (let i = 0, at = 0; i < vertices.length; i += 3, at += 16) {
    for (let j = 0; j < 3; j++) {
      const value = bytes.getFloat32(at + 4 * j, true);
      if (!Number.isFinite(value)) throw Error("Invalid position");
      vertices[i + j] = value;
    }
    tint.setHex(bytes.getUint32(at + 12) >>> 8).toArray(colors, i);
  }
  const geometry = new T.BufferGeometry();
  geometry.setAttribute("position", new T.BufferAttribute(vertices, 3));
  geometry.setAttribute("color", new T.BufferAttribute(colors, 3));
  return new T.Mesh(geometry, new T.MeshBasicMaterial({ vertexColors: true, side: T.DoubleSide }));
}

async function load(root: T.Group, { source, base, headers }: CardJob, signal?: AbortSignal) {
  async function bytes(path: string) {
    const remote = /^(https?:)?\/\//.test(path);
    const own = path.replace(/^\/api\/v1\/scenes\/[^/]+(?=\/previews\/)/, "");
    const response = remote
      ? await fetch(path, { signal })
      : await fetch(base + own, { headers, signal });
    if (!response.ok) throw Error("Surface unavailable");
    return response.arrayBuffer();
  }
  const chunks: T.Mesh[] = [];
  if (source.kind === "mesh") {
    for (const chunk of meshBundle(await bytes(source.path))) {
      const geometry = new T.BufferGeometry();
      geometry.setAttribute("position", new T.Float32BufferAttribute(chunk.values, 3));
      geometry.setIndex(chunk.indices);
      const mesh = new T.Mesh(geometry, clay(0xbabbbd));
      root.add(mesh);
      chunks.push(mesh);
    }
  } else if (source.kind === "scan") {
    const rows = lodRows(source.rows);
    const coarse = Math.min(...rows.map((row) => row.lod));
    for (const row of rows) {
      if (row.lod !== coarse) continue;
      const node = await readGlb(await bytes(row.url), PAGE);
      root.add(node);
      unlit(node, 0);
      if (valid(row.element.pose)) node.applyMatrix4(matrix(row.element.pose));
    }
  } else {
    for (const row of source.rows) {
      const group = new T.Group();
      root.add(group);
      if (valid(row.offset)) group.applyMatrix4(matrix(row.offset));
      const ref = row.evidenceRefs[0];
      if (ref === "agent/triangles-v1" || ref === "agent/photo-v1") {
        const data = await bytes("/previews/" + String(row.version));
        group.add(ref === "agent/photo-v1" ? await agentPhoto(data) : triangles(data));
      } else {
        for (const part of row.parts ?? []) {
          const mesh = new T.Mesh(new T.BoxGeometry(...part.size), clay(part.color));
          mesh.position.fromArray(part.pose);
          mesh.quaternion.fromArray(part.pose, 3).normalize();
          mesh.castShadow = mesh.receiveShadow = true;
          group.add(mesh);
        }
      }
    }
  }
  return { chunks, bytes };
}

function clay(color: number) {
  return new T.MeshStandardMaterial({
    color,
    side: T.DoubleSide,
    roughness: 0.95,
    flatShading: true,
  });
}

/** Filter before both plane fitting and framing so a floating shard cannot become a wall. */
function prepare(root: T.Group, cut: ReturnType<typeof cutaway>, source: CardJob["source"]) {
  root.updateMatrixWorld(true);
  const solids: Solid[] = [];
  root.traverse((node) => {
    if (!(node instanceof T.Mesh)) return;
    solids.push(solid(node as T.Mesh));
    cut.apply(node.material as T.Material);
  });
  const keep = source.kind === "agent" ? null : pieces(solids);
  const box = new T.Box3();
  const v = new T.Vector3();
  const surfaces = solids.map(({ corners, geometry }, s) => {
    const kept: number[] = [];
    let n = 0;
    for (let i = 0; i < corners.length / 3; i++) {
      if (keep && !keep[s]?.[Math.floor(i / 3)]) continue;
      if (keep) kept.push(geometry.index ? geometry.index.getX(i) : i);
      box.expandByPoint(v.fromArray(corners, i * 3));
      v.toArray(corners, n);
      n += 3;
    }
    if (keep) geometry.setIndex(kept);
    return { position: corners.subarray(0, n) };
  });
  if (box.isEmpty()) throw Error("Empty place");
  const room = fit(surfaces, box);
  const heights =
    source.kind === "mesh"
      ? source.photos
          .map((row) => row.pose)
          .filter(valid)
          .map((pose) => pose[1])
      : [];
  const partial = openRoof(room, box, heights);
  // The shader slices through tall triangles. Include the new top edges even when
  // both original upper corners will be discarded.
  const points = sample(surfaces);
  if (room.ceiling !== null) {
    for (const p of points) p.y = Math.min(p.y, room.ceiling - CEILING_BAND);
  }
  const { direction, shown } = corner(points, room, partial);
  if (!shown.length) throw Error("Hidden place");
  const centre = box.getCenter(v);
  // Only the furnishings cast shadows. A hidden ceiling or front wall would
  // otherwise darken the entire room.
  root.traverse((node) => {
    if (node.castShadow && new T.Box3().setFromObject(node).max.y >= box.max.y - CEILING_BAND)
      node.castShadow = false;
  });
  const reach = box.getSize(new T.Vector3()).length() * 2 + 1;
  cut.update(true, direction.clone().multiplyScalar(reach).add(centre), room);
  return { direction, shown, centre, reach };
}

/** Keep the same scale and cut throughout the turn. Only the camera moves. */
function cameras(model: ReturnType<typeof prepare>, frames: number) {
  const { direction, shown, centre, reach } = model;
  const up = new T.Vector3(0, 1, 0);
  const v = new T.Vector3();
  let width = 0;
  const views = Array.from({ length: frames }, (_, i) => {
    const camera = new T.OrthographicCamera();
    const angle = (i - (frames - 1) / 2) * T.MathUtils.degToRad(2);
    camera.position.copy(direction).applyAxisAngle(up, angle).multiplyScalar(reach).add(centre);
    camera.lookAt(centre);
    camera.updateMatrixWorld();
    const frame = new T.Box3();
    for (const p of shown) frame.expandByPoint(v.copy(p).applyMatrix4(camera.matrixWorldInverse));
    const size = frame.getSize(v);
    width = Math.max(width, size.x, (size.y * 4) / 3);
    return { camera, mid: frame.getCenter(new T.Vector3()) };
  });
  // Leave 3% at either edge for the shadow on a frameless card.
  const half = width / (2 * 0.94);
  return views.map(({ camera, mid }) => {
    camera.left = mid.x - half;
    camera.right = mid.x + half;
    camera.bottom = mid.y - half * 0.75;
    camera.top = mid.y + half * 0.75;
    camera.near = 0.01;
    camera.far = reach * 3;
    camera.updateProjectionMatrix();
    return camera;
  });
}

/** Set the viewport before the worker first requests a context. */
export function frameCanvas(turn: boolean) {
  const width = turn ? 512 : 768;
  return createCanvas(width, (width * 3) / 4);
}

export async function draw(
  job: CardJob,
  canvas: HTMLCanvasElement | OffscreenCanvas,
  signal?: AbortSignal,
) {
  const root = new T.Group();
  const textures: T.Texture[] = [];
  const sun = new T.DirectionalLight(0xfff6e4, 2.3);
  let renderer: T.WebGLRenderer | undefined;
  try {
    const { chunks, bytes } = await load(root, job, signal);
    signal?.throwIfAborted();
    const cut = cutaway();
    const model = prepare(root, cut, job.source);
    const weak =
      job.source.kind === "mesh" &&
      !(await paint(chunks, cut, textures, job.source, model.shown, bytes, signal));
    const cols = job.turn ? 5 : 1;
    const rows = job.turn ? 3 : 1;
    const views = cameras(model, cols * rows);
    const { width: w, height: h } = canvas;
    const sheet = createCanvas(w * cols, h * rows);
    const ctx = context2D(sheet);
    if (!ctx) return null;
    renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true });
    const scene = new T.Scene();
    const radius = model.reach / 3;
    sun.position.copy(model.direction).applyAxisAngle(new T.Vector3(0, 1, 0), -0.7);
    sun.position.y = 1.1;
    sun.position.multiplyScalar(model.reach).add(model.centre);
    sun.target.position.copy(model.centre);
    if (job.source.kind === "agent") {
      renderer.shadowMap.enabled = sun.castShadow = true;
      renderer.shadowMap.autoUpdate = false;
      renderer.shadowMap.needsUpdate = true;
      sun.shadow.camera = new T.OrthographicCamera(
        -radius,
        radius,
        radius,
        -radius,
        0.1,
        model.reach * 3,
      );
      sun.shadow.mapSize.set(1024, 1024);
      sun.shadow.normalBias = radius / 500;
      sun.shadow.radius = 3;
    }
    scene.add(root, sun, sun.target, new T.HemisphereLight(0xffffff, 0xc1cce3, 1.75));
    ctx.shadowColor = "rgba(3, 8, 17, 0.45)";
    ctx.shadowBlur = w * 0.025;
    ctx.shadowOffsetY = w * 0.018;
    for (const [i, camera] of views.entries()) {
      // On the page, let input and scrolling run between frames.
      if (signal) {
        await new Promise((done) => setTimeout(done, 0));
        signal.throwIfAborted();
      }
      renderer.render(scene, camera);
      ctx.drawImage(canvas, (i % cols) * w, Math.floor(i / cols) * h);
    }
    const pixels = ctx.getImageData(Math.floor(cols / 2) * w, Math.floor(rows / 2) * h, w, h).data;
    let opaque = 0;
    for (let i = 3; i < pixels.length; i += 4) if ((pixels[i] ?? 0) > 128) opaque++;
    if (opaque < w * h * 0.01) return null;
    const blob =
      "convertToBlob" in sheet
        ? await sheet.convertToBlob({ type: "image/webp", quality: 0.92 })
        : await new Promise<Blob | null>((resolve) => sheet.toBlob(resolve, "image/webp", 0.92));
    return blob
      ? { blob, weak: weak || (job.source.kind !== "agent" && !coherent(pixels, w)) }
      : null;
  } finally {
    sun.shadow.dispose();
    for (const texture of textures) texture.dispose();
    release(root);
    renderer?.dispose();
    renderer?.forceContextLoss();
  }
}
