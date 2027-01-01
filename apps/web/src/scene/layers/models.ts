import type { Object3D } from "three";
import type { BlockSets } from "../blocks/blocks";
import type { LodRow } from "./meshLod";

/**
 * Finished models that have been read, by row key. A model is tens of MB, so the live view
 * and the past draw the same nodes: whichever is on screen holds them.
 */
export function models() {
  return {
    tiles: new Map<string, { row: LodRow; node: Object3D }>(),
    drawn: new Set<string>(),
    reads: new Map<string, AbortController>(),
    /** When a failed read may be tried again. */
    failed: new Map<string, number>(),
    /** Models read block by block; made when a place first has one. */
    blocks: undefined as BlockSets | undefined,
  };
}
export type Models = ReturnType<typeof models>;
