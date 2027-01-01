import * as T from "three";
import type { Element } from "../store";
import type { Cutaway } from "../cutaway";

/**
 * The built textured mesh (contracts.md §5): elements `layer: "real", class: "mesh-lod"`,
 * `lod: 0` one coarse GLB for the whole scan, `lod: 1..n` finer tiles, each with its
 * GLB url and bounds. A newer build supersedes an older one through `supersededAt`.
 *
 * Legacy rows may supply `lod` and `url` in `attrs` or `asset`, or a GLB path in `evidenceRefs`.
 */
export interface LodRow {
  id: string;
  version: number;
  key: string;
  element: Element;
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
      element: e,
      key: e.id + "@" + String(e.version),
      lod,
      url,
      centre,
    });
  }
  return rows;
}

/** A model's path within its scene: published links include the scene, which the reader adds. */
export const previewPath = (url: string) =>
  url.replace(/^\/api\/v1\/scenes\/[^/]+(?=\/previews\/)/, "");

function publisher(row: LodRow) {
  const [kind, sensor, part] = row.id.split(":");
  if (part === "focus") return undefined; // A focus tile covers only part of the scan.
  return kind === "real" && sensor ? sensor : "";
}

/** A build made while its scan was recorded has seen only the place's first `through`
 * versions: what arrived since is not in it and must stay on screen. */
function seen(row: LodRow) {
  const ref = row.element.evidenceRefs.find((r) => r.startsWith("through:"));
  const version = ref === undefined ? NaN : Number(ref.slice("through:".length));
  return Number.isInteger(version) ? Math.min(version, row.version) : row.version;
}

/** A whole-scan build replaces only its publisher's earlier revisions. A revisit
 * can start before the previous build publishes. Legacy levels have no publisher. */
export function buildCoverage(rows: readonly LodRow[], elements: readonly Element[]) {
  const versions = new Map<string, number>();
  for (const row of rows) {
    const key = publisher(row);
    if (key !== undefined) versions.set(key, Math.max(versions.get(key) ?? 0, seen(row)));
  }
  const legacy = versions.get("") ?? 0;
  // mesh:<sensor>:<anchor>, kf:<sensor>:<frame> and the room's live anchor keys.
  const builtThrough = (id: string) => versions.get(id.split(":")[1] ?? "") ?? legacy;
  // A surface that changed since such a build is painted by older photos too.
  const recording = new Set(rows.filter((r) => seen(r) < r.version).map(publisher));
  const live = elements.filter((e) => {
    if (e.layer !== "mesh" && e.layer !== "photo") return false;
    const sensor = e.id.split(":")[1] ?? "";
    if (e.layer === "photo" && recording.has(sensor)) return true;
    // Full photos read from the recording are stored after the build, but show nothing it
    // hasn't seen. Drawn as live ones, each laid its bare depth over the model.
    if (e.source === "capture" && versions.has(sensor)) return false;
    return e.version > builtThrough(e.id);
  });
  // Win depth ties even against the finest built tile, without drawing through walls.
  const offset = -1 - Math.max(...rows.map((row) => row.lod));
  return { live, builtThrough, offset };
}
export type BuildCoverage = ReturnType<typeof buildCoverage>;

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
  // A fine level replaces only its own scan's coarse tiles. A second scan
  // may still be loading, or may never publish that fine level at all.
  const scans = new Map<string, LodRow[]>();
  for (const row of rows) {
    const key = publisher(row) ?? row.id.replace(/:lod\d+$/, "");
    const scan = scans.get(key) ?? [];
    scan.push(row);
    scans.set(key, scan);
  }
  const visible = new Set<number>();
  const visibleKeys = new Set<string>();
  const covered: LodRow[] = [];
  for (const scan of scans.values()) {
    const levels = [...new Set(scan.map((r) => r.lod))].sort((a, b) => a - b);
    const complete = (lod: number) => scan.every((r) => r.lod !== lod || drawn.has(r.key));
    levels.forEach((lod, i) => {
      if (i === 0 && complete(lod)) covered.push(...scan);
      const finer = levels[i + 1];
      if (finer !== undefined && complete(finer)) return;
      for (const row of scan) {
        if (row.lod !== lod || !loaded.has(row.key)) continue;
        visible.add(lod);
        visibleKeys.add(row.key);
      }
    });
  }
  const next = rows
    .filter((r) => !loaded.has(r.key))
    .sort((a, b) => a.lod - b.lod || a.centre.distanceTo(eye) - b.centre.distanceTo(eye));
  const liveHidden = rows.length > 0 && covered.length === rows.length;
  return { visible, visibleKeys, next, liveHidden, covered };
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
