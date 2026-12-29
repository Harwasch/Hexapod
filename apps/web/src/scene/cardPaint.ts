import * as T from "three";
import type { SurfaceSource } from "./cardModel";
import { inverted, keyframe, upright } from "./layers/patch";
import { choose, FAR, NEAR, OCCLUDED, OCCLUDED_SHARE, viewOf } from "./layers/projector";
import type { Cutaway } from "./cutaway";
import { projected, SLOTS } from "./layers/projected";
import { valid } from "./simulator/pose";

type MeshSource = Extract<SurfaceSource, { kind: "mesh" }>;
type Row = MeshSource["photos"][number];

/** Estimate coverage before fetching. Intrinsics arrive with the JPEG, so use
 * a conservative phone frustum and let the Real view's greedy picker favour
 * newly covered parts of the cutaway over near-duplicate frames. */
export function selectPhotos(rows: Row[], shown: T.Vector3[]) {
  const columns = new Map<string, Float32Array>();
  const candidates = new Map<string, Row>();
  const points = shown.filter((_, i) => i % Math.ceil(shown.length / 512) === 0);
  const p = new T.Vector3();
  for (const row of rows) {
    if (!valid(row.pose)) continue;
    const { view } = viewOf(row.pose);
    const values = new Float32Array(points.length);
    points.forEach((point, i) => {
      p.copy(point).applyMatrix4(view);
      const z = -p.z;
      if (z < NEAR || z > FAR) return;
      const edge = Math.max(Math.abs(p.x) * 1.6, Math.abs(p.y) * 2.1) / z;
      if (edge < 1) values[i] = (100 * (1 - edge)) / z;
    });
    columns.set(row.id, values);
    candidates.set(row.id, row);
  }
  return choose(columns, SLOTS).flatMap((id) => candidates.get(id) ?? []);
}

interface Frame
  extends ReturnType<typeof viewOf>, Pick<ReturnType<typeof keyframe>, "w" | "h" | "depth" | "k"> {
  turn: number;
  pixels: Uint8ClampedArray;
  width: number;
  height: number;
}

export function createCanvas(w: number, h: number) {
  if (typeof document === "undefined") return new OffscreenCanvas(w, h);
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  return canvas;
}

export function context2D(
  canvas: HTMLCanvasElement | OffscreenCanvas,
): CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D | null {
  return canvas.getContext("2d");
}

async function decode(data: ArrayBuffer, pose: number[]): Promise<Frame> {
  const { w, h, depth, k, jpeg } = keyframe(data);
  const bitmap = await createImageBitmap(new Blob([jpeg], { type: "image/jpeg" }));
  try {
    const scale = Math.min(1, 512 / Math.max(bitmap.width, bitmap.height));
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));
    const ctx = context2D(createCanvas(width, height));
    if (!ctx) throw Error("No photo canvas");
    ctx.drawImage(bitmap, 0, 0, width, height);
    const turn = inverted(bitmap.width, bitmap.height, k[0], k[1]) ? upright(pose, true) : 0;
    return {
      ...viewOf(pose),
      w,
      h,
      depth,
      k,
      turn,
      width,
      height,
      pixels: ctx.getImageData(0, 0, width, height).data,
    };
  } finally {
    bitmap.close();
  }
}

const camera = new T.Vector3();
/** Depth belongs to the sensor frame, even on servers returning a turned JPEG.
 * Reject unknown depth and surfaces on either side of a depth discontinuity. */
export function samplePixel(frame: Frame, p: T.Vector3) {
  camera.copy(p).applyMatrix4(frame.view);
  const z = -camera.z;
  if (z < NEAR || z > FAR) return -1;
  const {
    k: [fx, fy, cx, cy],
    w,
    h,
    depth,
    turn,
    width,
    height,
  } = frame;
  let u = (fx * camera.x) / z + cx,
    v = cy - (fy * camera.y) / z;
  if (Math.min(u, 1 - u, v, 1 - v) <= 0) return -1;
  const d = depth[Math.floor(v * h) * w + Math.floor(u * w)];
  if (!d || Math.abs(z - d) > OCCLUDED + OCCLUDED_SHARE * d) return -1;
  if (turn === 90) [u, v] = [1 - v, u];
  if (turn === 270) [u, v] = [v, 1 - u];
  return 4 * (Math.floor(v * height) * width + Math.floor(u * width));
}

/** Require a third directly observed, and 18 levels of sRGB luminance
 * standard deviation. Never count extrapolated colours towards legibility. */
export function readable(coverage: number, contrast: number) {
  return coverage >= 1 / 3 && contrast >= 18;
}

function fill(
  geometry: T.BufferGeometry,
  colors: T.BufferAttribute,
  seen: Uint8Array,
  mean: T.Color,
) {
  const index = geometry.index;
  if (!index) return;
  // Grow into small gaps along triangle edges only, never through a wall.
  for (let ring = 1; ring <= 4; ring++) {
    for (let i = 0; i < index.count; i += 3) {
      for (let j = 0; j < 3; j++) {
        const from = index.getX(i + j);
        if (!seen[from] || seen[from] !== ring) continue;
        for (let k = 0; k < 3; k++) {
          const to = index.getX(i + k);
          if (seen[to]) continue;
          colors.copyAt(to, colors, from);
          seen[to] = ring + 1;
        }
      }
    }
  }
  for (let i = 0; i < seen.length; i++) if (!seen[i]) colors.setXYZ(i, mean.r, mean.g, mean.b);
}

/** Estimate the warm/cool cast once for the whole set so overlapping photos
 * stay consistent. Ignore dark and strongly coloured surfaces. Bend the sRGB
 * mid-tones by at most 32 levels, keeping black and white fixed. */
export function balance(photos: Uint8ClampedArray[]) {
  let cast = 0,
    bright = 0,
    samples = 0;
  for (const pixels of photos)
    for (let i = 0; i < pixels.length; i += 64) {
      const r = pixels[i] ?? 0,
        g = pixels[i + 1] ?? 0,
        b = pixels[i + 2] ?? 0;
      samples++;
      if (g < 200 || Math.min(r, b) < 100) continue;
      cast += r - b;
      bright++;
    }
  if (!bright || bright < samples / 20 || Math.abs(cast / bright) < 24) return;
  const shift = T.MathUtils.clamp(cast / bright / 2, -32, 32);
  const curve = Array.from({ length: 256 }, (_, i) => shift * 4 * (i / 255) * (1 - i / 255));
  for (const pixels of photos)
    for (let i = 0; i < pixels.length; i += 4) {
      const r = pixels[i] ?? 0,
        b = pixels[i + 2] ?? 0;
      pixels[i] = r - (curve[r] ?? 0) / 2;
      pixels[i + 2] = b + (curve[b] ?? 0);
    }
}

export async function paint(
  meshes: T.Mesh[],
  cut: Cutaway,
  textures: T.Texture[],
  source: MeshSource,
  shown: T.Vector3[],
  bytes: (path: string) => Promise<ArrayBuffer>,
  signal?: AbortSignal,
) {
  const frames: Frame[] = [];
  for (const row of selectPhotos(source.photos, shown)) {
    signal?.throwIfAborted();
    const path =
      "/previews/" + String(row.version) + (source.max ? "?max=" + String(source.max) : "");
    const photo = await bytes(path)
      .then((data) => decode(data, row.pose))
      .catch(() => null);
    if (photo) frames.push(photo);
  }
  signal?.throwIfAborted();
  if (!frames.length) return false;
  balance(frames.map((frame) => frame.pixels));
  const p = new T.Vector3(),
    normal = new T.Vector3(),
    ray = new T.Vector3();
  const color = new T.Color(),
    mean = new T.Color(0);
  let total = 0,
    count = 0,
    sum = 0,
    squares = 0;
  const chunks = meshes.map(({ geometry }) => {
    geometry.computeVertexNormals();
    const positions = geometry.getAttribute("position");
    const normals = geometry.getAttribute("normal");
    const colors = new T.BufferAttribute(new Float32Array(positions.count * 3), 3);
    const seen = new Uint8Array(positions.count);
    for (let i = 0; i < positions.count; i++) {
      normal.fromBufferAttribute(normals, i);
      if (!normal.lengthSq()) continue;
      total++;
      p.fromBufferAttribute(positions, i);
      let best = 0;
      for (const frame of frames) {
        const at = samplePixel(frame, p);
        if (at < 0) continue;
        ray.subVectors(frame.eye, p);
        const score = Math.abs(ray.dot(normal)) / ray.lengthSq();
        if (score <= best) continue;
        best = score;
        const rgb = frame.pixels;
        color.setRGB((rgb[at] ?? 0) / 255, (rgb[at + 1] ?? 0) / 255, (rgb[at + 2] ?? 0) / 255);
      }
      if (!best) continue;
      seen[i] = 1;
      const y = 255 * (0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b);
      sum += y;
      squares += y * y;
      count++;
      color.convertSRGBToLinear();
      mean.add(color);
      colors.setXYZ(i, color.r, color.g, color.b);
    }
    geometry.setAttribute("color", colors);
    return { geometry, colors, seen };
  });
  if (count) mean.multiplyScalar(1 / count);
  else mean.set(0xbabbbd);
  for (const chunk of chunks) fill(chunk.geometry, chunk.colors, chunk.seen, mean);
  const pass = projected(cut, 0xffffff);
  const material = pass.material;
  // Use the same per-pixel detail pass as Real. Where it has no sample,
  // interpolate the filled vertex colours instead of a constant grey. Match
  // samplePixel's two-sided depth check and skip unknown depth here too.
  material.vertexColors = true;
  material.vertexShader = material.vertexShader.replace(
    "void main() {",
    "varying vec3 base;\nvoid main() { base = color;",
  );
  material.fragmentShader = material.fragmentShader
    .replace("uniform vec3 base;", "varying vec3 base;")
    // Real shades its untextured grey base. Here the vertex colours already
    // include the lighting in the photo, even where projection misses.
    .replace(/vec3 shade = [^;]+;/, "vec3 shade = base;")
    .replaceAll("step(z, limit)", "step(abs(z-d),limit-d)*step(0.01,d)");
  pass.bind(
    frames.map((frame) => {
      const { depth, w, h, k, pixels, width, height, view, turn } = frame;
      const map = new T.DataTexture(new Uint8Array(pixels.buffer), width, height);
      map.colorSpace = T.SRGBColorSpace;
      map.magFilter = map.minFilter = T.LinearFilter;
      map.needsUpdate = true;
      const range = new T.DataTexture(depth, w, h, T.RedFormat, T.FloatType);
      range.needsUpdate = true;
      textures.push(map, range);
      return {
        map,
        depth: range,
        k,
        view,
        turn: turn / 90,
        pixels: turn ? height : width,
        sharp: 1,
      };
    }),
  );
  for (const mesh of meshes) {
    if (!Array.isArray(mesh.material)) mesh.material.dispose();
    mesh.material = material;
  }

  return count > 0 && readable(count / total, Math.sqrt(squares / count - (sum / count) ** 2));
}
