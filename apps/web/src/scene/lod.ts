import { decode, type Packet } from "@twin/live";

/**
 * Proposed `GET /scenes/{id}/lod` (server worker, R13). Lets a viewer draw a
 * coarse place within a second, then refine. A 404 means the server predates
 * it, and the viewer falls back to per-revision previews.
 *
 * - `version`: the scene revision the levels cover. Mesh chunks committed
 *   later load individually.
 * - `mesh`: whole-place levels, coarse first. Each `path` is relative to the
 *   scene base and returns concatenated v1 mesh add packets in place
 *   coordinates (each packet at most 65535 vertices).
 * - `photoMax`: longest edge in pixels that `/previews/{version}?max=` honours
 *   for keyframes (same T2KF layout, smaller JPEG). Absent: no thumbnails.
 */
export interface LodManifest {
  version: number;
  mesh: { level: number; triangles: number; path: string }[];
  photoMax?: number | null;
}

export type Chunk = Extract<Packet, { kind: "add" | "update" }>;

/** Total budget for the manifest plus the coarse level before per-chunk fallback. */
export const LOD_FALLBACK_MS = 1500;

export function isManifest(value: unknown): value is LodManifest {
  if (!value || typeof value !== "object") return false;
  const v = value as Partial<LodManifest>;
  return (
    typeof v.version === "number" &&
    Array.isArray(v.mesh) &&
    v.mesh.every(
      (m) =>
        m !== null &&
        typeof m.path === "string" &&
        m.path.startsWith("/") &&
        typeof m.level === "number",
    )
  );
}

/** Split a level into its v1 mesh packets. Malformed tails are dropped. */
export function meshBundle(bytes: ArrayBuffer): Chunk[] {
  const view = new DataView(bytes);
  const chunks: Chunk[] = [];
  let at = 0;
  while (at + 22 <= bytes.byteLength) {
    const vertices = view.getUint16(at + 18, true);
    const indices = view.getUint16(at + 20, true);
    const end = at + 22 + vertices * 12 + indices * 2;
    if (end > bytes.byteLength) break;
    const p = decode(new Uint8Array(bytes, at, end - at));
    if (p.kind !== "add" && p.kind !== "update") break;
    chunks.push(p);
    at = end;
  }
  return chunks;
}
