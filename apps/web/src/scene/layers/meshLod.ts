import * as T from "three";
import type { Element } from "../store";
import type { Cutaway } from "../cutaway";

/**
 * The built textured mesh (contracts.md §5): elements `layer: "real", class: "mesh-lod"`,
 * `lod: 0` one coarse GLB for the whole place, `lod: 1..n` finer tiles, each with its
 * GLB url and bounds. A newer build supersedes an older one through `supersededAt`.
 *
 * Proposed fields until the API publishes the schema: `lod` and `url` on the element.
 * Also read from `attrs` or `asset`, and the url from a GLB path in `evidenceRefs`.
 */
export interface LodRow {
  id: string;
  version: number;
  key: string;
  lod: number;
  url: string;
  centre: T.Vector3;
}

type Loose = Element & {
  lod?: unknown;
  url?: unknown;
  attrs?: Record<string, unknown> | null;
  asset?: Record<string, unknown> | null;
};

function field(e: Loose, name: string) {
  return (e as unknown as Record<string, unknown>)[name] ?? e.attrs?.[name] ?? e.asset?.[name];
}

export function lodRows(elements: readonly Element[]): LodRow[] {
  const rows: LodRow[] = [];
  for (const e of elements as Loose[]) {
    if (e.layer !== "real" || e.class !== "mesh-lod") continue;
    const lod = Number(field(e, "lod") ?? /:lod:(\d+)/.exec(e.id)?.[1]);
    const given = field(e, "url");
    const url =
      typeof given === "string" ? given : e.evidenceRefs.find((ref) => /\.glb(\?|$)/i.test(ref));
    if (!Number.isInteger(lod) || lod < 0 || !url) continue;
    const b = e.bounds;
    const centre =
      b.length >= 6
        ? new T.Vector3(
            ((b[0] ?? 0) + (b[3] ?? 0)) / 2,
            ((b[1] ?? 0) + (b[4] ?? 0)) / 2,
            ((b[2] ?? 0) + (b[5] ?? 0)) / 2,
          )
        : new T.Vector3();
    rows.push({
      id: e.id,
      version: e.version,
      key: e.id + "@" + String(e.version),
      lod,
      url,
      centre,
    });
  }
  return rows;
}

/**
 * What to draw and fetch. The live textured mesh stays until the whole coarsest level is
 * drawn, so there is never a blank frame; a level stays until the next finer level is
 * complete; fetches go coarse first, nearest the camera first within a level.
 */
export function plan(
  rows: readonly LodRow[],
  loaded: ReadonlySet<string>,
  eye: T.Vector3,
  drawn = loaded,
) {
  const levels = [...new Set(rows.map((r) => r.lod))].sort((a, b) => a - b);
  const complete = (lod: number) => rows.every((r) => r.lod !== lod || drawn.has(r.key));
  const visible = new Set<number>();
  levels.forEach((lod, i) => {
    const finer = levels[i + 1];
    const any = rows.some((r) => r.lod === lod && loaded.has(r.key));
    if (any && (finer === undefined || !complete(finer))) visible.add(lod);
  });
  const next = rows
    .filter((r) => !loaded.has(r.key))
    .sort((a, b) => a.lod - b.lod || a.centre.distanceTo(eye) - b.centre.distanceTo(eye));
  const first = levels[0];
  return { visible, next, liveHidden: first !== undefined && complete(first) };
}

/** Photo textures are already lit: draw them unlit, finer levels in front of coarser. */
export function unlit(root: T.Object3D, lod: number, cutaway?: Cutaway) {
  root.traverse((node) => {
    if (!(node instanceof T.Mesh)) return;
    const old = (Array.isArray(node.material) ? node.material[0] : node.material) as
      T.MeshStandardMaterial | undefined;
    const map = old?.map ?? null;
    if (map) map.colorSpace = T.SRGBColorSpace;
    const material = new T.MeshBasicMaterial({
      map,
      color: map ? 0xffffff : (old?.color ?? new T.Color(0xe9edf2)),
      vertexColors: !!(node.geometry as T.BufferGeometry).getAttribute("color"),
      side: T.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -lod,
      polygonOffsetUnits: -lod,
    });
    cutaway?.apply(material);
    for (const m of Array.isArray(node.material) ? node.material : [node.material]) {
      if (m !== old) (m as T.Material).dispose();
    }
    old?.dispose();
    node.material = material;
    node.userData.pick = true;
  });
}

export function release(root: T.Object3D) {
  root.removeFromParent();
  root.traverse((node) => {
    if (!(node instanceof T.Mesh)) return;
    (node.geometry as T.BufferGeometry).dispose();
    const material = node.material as T.MeshBasicMaterial;
    material.map?.dispose();
    material.dispose();
  });
}
