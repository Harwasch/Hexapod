import * as T from "three";

/**
 * Rough GPU bytes held by what a scene draws: vertex buffers, indices and textures (with
 * mipmaps). Cached per resource, so a pass over a large place costs a traversal, not a copy.
 * It is an estimate for a budget, not an exact driver figure.
 */
const sizes = new WeakMap<object, number>();
function geometryBytes(g: T.BufferGeometry) {
  let bytes = sizes.get(g);
  if (bytes != null) return bytes;
  bytes = 0;
  for (const a of Object.values(g.attributes)) bytes += (a as T.BufferAttribute).array.byteLength;
  if (g.index) bytes += g.index.array.byteLength;
  sizes.set(g, bytes);
  return bytes;
}
function textureBytes(t: T.Texture) {
  let bytes = sizes.get(t);
  if (bytes != null) return bytes;
  const image = t.image as { width?: number; height?: number } | null;
  const w = image?.width ?? 0,
    h = image?.height ?? 0;
  bytes = w * h * 4 * (t.generateMipmaps ? 4 / 3 : 1);
  if (w && h) sizes.set(t, bytes);
  return bytes;
}
export function gpuBytes(root: T.Object3D) {
  const seen = new Set<object>();
  let total = 0;
  root.traverse((node) => {
    const drawn = node as T.Mesh;
    if (drawn.geometry && !seen.has(drawn.geometry)) {
      seen.add(drawn.geometry);
      total += geometryBytes(drawn.geometry);
    }
    const materials = drawn.material
      ? Array.isArray(drawn.material)
        ? drawn.material
        : [drawn.material]
      : [];
    for (const m of materials)
      for (const value of Object.values(m))
        if (value instanceof T.Texture && !seen.has(value)) {
          seen.add(value);
          total += textureBytes(value as T.Texture);
        }
  });
  return total;
}

/**
 * What this device can hold before layers should drop detail: about a quarter of reported
 * RAM, within 384 MB (phones, small laptops) and 1.5 GB. Browsers without deviceMemory
 * (Safari, Firefox) get the touch-or-not guess.
 */
export function gpuCap(nav: Partial<Navigator> & { deviceMemory?: number } = navigator) {
  const touch =
    (nav.maxTouchPoints ?? 0) > 0 && /Mobi|iPhone|iPad|Android/.test(nav.userAgent ?? "");
  const gb = nav.deviceMemory ?? (touch ? 4 : 8);
  const mb = Math.min(1536, Math.max(384, (gb * 1024) / 4));
  return (touch ? Math.min(mb, 640) : mb) * 1024 * 1024;
}
