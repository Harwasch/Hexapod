import type { Element } from "../store";
import type { LodRow } from "../layers/meshLod";

/**
 * A finished model's block file: an element `layer: "real", class: "mesh-blocks"` beside the
 * build's `mesh-lod` levels, with the same evidence. Level 0 still opens the place and takes
 * over from the live view; the blocks stand in for every finer whole-scan level.
 */
export interface BlockRow {
  key: string;
  element: Element;
  url: string;
}
const scan = (id: string) => id.replace(/:(lod\d+|blocks)$/, "");

export function blockRows(elements: readonly Element[], levels: readonly LodRow[]): BlockRow[] {
  return elements.flatMap((e) => {
    const url = (e as { url?: unknown }).url;
    if (e.layer !== "real" || e.class !== "mesh-blocks" || typeof url !== "string") return [];
    // Blocks of another build than the coarse level on screen are not this model's.
    const coarse = levels.find((l) => l.lod === 0 && scan(l.id) === scan(e.id));
    if (coarse?.element.evidenceRefs.join() !== e.evidenceRefs.join()) return [];
    return [{ key: e.id + "@" + String(e.version), element: e, url }];
  });
}
/** The levels still read and drawn one by one, when `blocks` stand in for the finer ones. */
export function without(levels: readonly LodRow[], blocks: readonly BlockRow[]) {
  const cut = new Set(blocks.map((b) => scan(b.element.id)));
  return levels.filter((l) => l.lod === 0 || !cut.has(scan(l.id)));
}
/** The coarse levels that `standing` blocks cover. */
export function stoodFor(levels: readonly LodRow[], standing: readonly BlockRow[]) {
  const cut = new Set(standing.map((b) => scan(b.element.id)));
  return new Set(levels.filter((l) => cut.has(scan(l.id))).map((l) => l.key));
}
/** Every level of the scans that `coarse` covers: what a build replaces counts all of them. */
export function withFiner(coarse: readonly LodRow[], levels: readonly LodRow[]) {
  const whole = new Set(coarse.map((l) => scan(l.id)));
  const keys = new Set(coarse.map((l) => l.key));
  return levels.filter((l) => keys.has(l.key) || whole.has(scan(l.id)));
}
