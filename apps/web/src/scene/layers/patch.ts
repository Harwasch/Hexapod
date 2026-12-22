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
  if (![fx, fy, cx, cy].every(Number.isFinite) || fx <= 0 || fy <= 0) throw Error("Invalid camera");
  const position: number[] = [],
    uv: number[] = [],
    index: number[] = [];
  function depth(i: number) {
    return view.getUint16(24 + i * 2, true) / 1000;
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
  return { geometry, jpeg: data.slice(end) };
}

/**
 * Photos sit on measured depth, while the ARKit mesh is smoothed and can lie
 * a few centimetres in front, hiding the photo. Scale toward the capturing
 * camera: from that camera the projection is unchanged.
 */
export const PULL = 0.98;

export async function projection(data: ArrayBuffer, pose: number[]) {
  const { geometry, jpeg } = depthPatch(data);
  geometry.scale(PULL, PULL, PULL);
  const bitmap = await createImageBitmap(new Blob([jpeg], { type: "image/jpeg" }));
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
    dispose() {
      bitmap.close();
      geometry.dispose();
      material.dispose();
      map.dispose();
    },
  };
}
