import * as T from "three";

/** T2KF stores depth at pixel centres, +Y up, looking down -Z. Never span a depth edge. */
export function depthPatch(data: ArrayBuffer) {
  const view = new DataView(data);
  if (view.getUint32(0) !== 0x54324b46) throw Error("Unknown keyframe");
  const w = view.getUint16(4, true),
    h = view.getUint16(6, true);
  const end = 24 + 2 * w * h;
  if (!w || !h || end >= data.byteLength || w > 160 || h > 120) throw Error("Invalid depth grid");
  const fx = view.getFloat32(8, true),
    fy = view.getFloat32(12, true);
  const cx = view.getFloat32(16, true),
    cy = view.getFloat32(20, true);
  const k = [fx, fy, cx, cy] as const;
  const geometry = depthGrid(w, h, k, (i) => view.getUint16(24 + i * 2, true));
  return { geometry, jpeg: data.slice(end), k };
}

export function depthGrid(
  w: number,
  h: number,
  [fx, fy, cx, cy]: readonly [number, number, number, number],
  mm: (i: number) => number,
) {
  if (![fx, fy, cx, cy].every(Number.isFinite) || fx <= 0 || fy <= 0) throw Error("Invalid camera");
  const position: number[] = [],
    uv: number[] = [],
    index: number[] = [];
  function depth(i: number) {
    return mm(i) / 1000;
  }
  function face(a: number, b: number, c: number) {
    const near = Math.min(depth(a), depth(b), depth(c)),
      far = Math.max(depth(a), depth(b), depth(c));
    if (near >= 0.15 && far <= 10 && far - near < 0.08 * near) index.push(a, b, c);
  }
  for (let i = 0; i < w * h; i++) {
    const x = i % w,
      y = Math.floor(i / w),
      u = (x + 0.5) / w,
      v = (y + 0.5) / h,
      d = depth(i);
    position.push(((u - cx) * d) / fx, ((cy - v) * d) / fy, -d);
    uv.push(u, v);
    if (x + 1 < w && y + 1 < h) {
      face(i, i + w, i + 1);
      face(i + 1, i + w, i + w + 1);
    }
  }
  const geometry = new T.BufferGeometry();
  geometry.setAttribute("position", new T.Float32BufferAttribute(position, 3));
  geometry.setAttribute("uv", new T.Float32BufferAttribute(uv, 2));
  geometry.setIndex(index);
  return geometry;
}

/**
 * The image is turned 90 degrees from the camera its normalized intrinsics
 * describe (square pixels: width / height = fy / fx). A square camera cannot tell.
 */
export function inverted(width: number, height: number, fx: number, fy: number) {
  const expected = Math.log(fy / fx),
    actual = Math.log(width / height);
  return Math.abs(expected) > 0.15 && Math.abs(actual + expected) < Math.abs(actual - expected);
}

/**
 * The phone's clockwise video rotation (`PreviewRotation.degrees`) from gravity,
 * the same rule as the API's `keyframes.upright`: world up along the image's +X
 * picks 90 or 270 for a turned image, else 0 or 180.
 */
export function upright(pose: number[], turned: boolean) {
  const [x = 0, y = 0, z = 0, w = 1] = pose.slice(3, 7);
  const n = Math.hypot(x, y, z, w) || 1;
  const upX = (2 * (x * y + w * z)) / (n * n),
    upY = 1 - (2 * (x * x + z * z)) / (n * n);
  if (turned) return upX > 0 ? 270 : 90;
  return upY < -Math.abs(upX) ? 180 : 0;
}

/**
 * Point sensor-space UVs (v down) at an image shown turned `degrees` clockwise.
 * Old video keyframes were stored that way; the API now turns them back, so
 * this only guards against an older server.
 */
export function turnUv(uv: Float32Array, degrees: number) {
  for (let i = 0; i < uv.length; i += 2) {
    const u = uv[i] ?? 0,
      v = uv[i + 1] ?? 0;
    if (degrees === 90) [uv[i], uv[i + 1]] = [1 - v, u];
    else if (degrees === 270) [uv[i], uv[i + 1]] = [v, 1 - u];
    else if (degrees === 180) [uv[i], uv[i + 1]] = [1 - u, 1 - v];
  }
}

/** The API's comment on a keyframe it turned or re-ranged on read (apps/api keyframes.py). */
const READ_FIX = "T2KF sensor full-range on read";

/**
 * The stored pixels were wrong and were corrected on read. Anything fitted from
 * the stored pixels, such as the worker's first splat tile, carries the old error.
 */
export function corrected(jpeg: ArrayBuffer) {
  const head = new Uint8Array(jpeg, 0, Math.min(jpeg.byteLength, 96));
  return new TextDecoder("latin1").decode(head).includes(READ_FIX);
}

/**
 * Photos sit on measured depth, while the ARKit mesh is smoothed and can lie
 * a few centimetres in front, hiding the photo. Scale toward the capturing
 * camera: from that camera the projection is unchanged.
 */
export const PULL = 0.98;

export async function projection(data: ArrayBuffer, pose: number[]) {
  const { geometry, jpeg, k } = depthPatch(data);
  geometry.scale(PULL, PULL, PULL);
  const bitmap = await createImageBitmap(new Blob([jpeg], { type: "image/jpeg" }));
  const turned = inverted(bitmap.width, bitmap.height, k[0], k[1]);
  if (turned) {
    const uv = geometry.getAttribute("uv") as T.BufferAttribute;
    turnUv(uv.array as Float32Array, upright(pose, true));
    uv.needsUpdate = true;
  }
  const map = new T.Texture(bitmap);
  map.flipY = false;
  map.colorSpace = T.SRGBColorSpace;
  map.needsUpdate = true;
  const material = new T.MeshBasicMaterial({ map, transparent: true, side: T.DoubleSide });
  material.forceSinglePass = true;
  const mesh = new T.Mesh(geometry, material);
  mesh.position.fromArray(pose);
  mesh.quaternion.fromArray(pose, 3).normalize();
  mesh.renderOrder = 2;
  mesh.userData.pick = true;
  return {
    mesh,
    stale: turned || corrected(jpeg),
    dispose() {
      bitmap.close();
      geometry.dispose();
      material.dispose();
      map.dispose();
    },
  };
}

/** A T2KF keyframe's camera, depth grid in metres (0 unknown) and JPEG, without geometry. */
export function keyframe(data: ArrayBuffer) {
  const view = new DataView(data);
  if (view.getUint32(0) !== 0x54324b46) throw Error("Unknown keyframe");
  const w = view.getUint16(4, true),
    h = view.getUint16(6, true);
  const end = 24 + 2 * w * h;
  if (!w || !h || end >= data.byteLength || w > 160 || h > 120) throw Error("Invalid depth grid");
  const k = [0, 1, 2, 3].map((i) => view.getFloat32(8 + 4 * i, true)) as [
    number,
    number,
    number,
    number,
  ];
  if (!k.every(Number.isFinite) || k[0] <= 0 || k[1] <= 0) throw Error("Invalid camera");
  const depth = new Float32Array(w * h);
  for (let i = 0; i < w * h; i++) {
    const d = view.getUint16(24 + i * 2, true) / 1000;
    depth[i] = d >= 0.15 && d <= 10 ? d : 0;
  }
  return { w, h, k, depth, jpeg: data.slice(end) };
}
