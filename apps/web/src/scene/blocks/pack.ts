/**
 * A finished model cut into detail blocks (research note `blocks-format.md`, `blocks/1`), in
 * one file so that a place still stores one object per model:
 *
 *   "TVBK" · u32 version (1) · u32 index length · index, UTF-8 JSON · the blocks' GLBs
 *
 * The index is the set's 3D Tiles 1.1 `tileset.json`, each `content.extras` also naming where
 * its GLB lies: `at: [offset, length]`, from the first byte after the index. A viewer reads the
 * index, then only the blocks it wants, by byte range. The children of a block lie side by side:
 * they are only ever shown together, so one request reads them all.
 */
export const MAGIC = 0x4b425654;
export const HEAD = 12;
/** The first read: most rooms' whole index, in one request. */
export const FIRST = 64 * 1024;
/** An index past this is not one of ours. */
const MOST = 16 * 1024 * 1024;

export type Picture = [width: number, height: number, kind: "ktx2" | "jpeg"];
export interface Block {
  id: number;
  parent: number;
  children: number[];
  /** How far the block is from the truth, metres: its shape or one colour pixel. */
  error: number;
  /** min xyz, max xyz, in the GLB's own frame (Y up). */
  box: readonly [number, number, number, number, number, number];
  /** Geometry bytes on the GPU. */
  geometry: number;
  pictures: Picture[];
  /** Where its GLB lies in the file. */
  start: number;
  length: number;
}

interface Tile {
  boundingVolume?: { box?: number[] };
  geometricError?: number;
  content?: {
    extras?: { gpuBytes?: number; textures?: Picture[]; at?: [number, number] };
  };
  children?: Tile[];
}

/** Picture bytes on the GPU with mipmaps. KTX2 stays at a byte a pixel where the GPU takes it. */
export const pictureBytes = ([w, h, kind]: Picture, compressed: boolean) =>
  w * h * (kind === "ktx2" && compressed ? 1 : 4) * (4 / 3);

/** Total bytes of header and index, from the file's first bytes. */
export function indexEnd(head: ArrayBuffer) {
  const at = new DataView(head);
  if (head.byteLength < HEAD || at.getUint32(0, true) !== MAGIC || at.getUint32(4, true) !== 1)
    throw Error("Not a block file");
  const length = at.getUint32(8, true);
  if (length > MOST) throw Error("Block index too large");
  return HEAD + length;
}

/** A 3D Tiles box (centre and three half axes, Z up) as a Y-up min and max. */
function bounds(box: number[] | undefined): Block["box"] {
  if (box?.length !== 12 || !box.every(Number.isFinite)) throw Error("Bad block box");
  const n = (i: number) => box[i] ?? 0;
  const half = (k: number) => Math.abs(n(3 + k)) + Math.abs(n(6 + k)) + Math.abs(n(9 + k));
  // (x, y, z) in the GLB is (x, -z, y) in the box.
  const [x, y, z] = [n(0), n(2), -n(1)];
  const [a, b, c] = [half(0), half(2), half(1)];
  return [x - a, y - b, z - c, x + a, y + b, z + c];
}

/** The blocks, parents before children; the whole place coarse is the first. */
export function readIndex(file: ArrayBuffer): Block[] {
  const end = indexEnd(file);
  if (file.byteLength < end) throw Error("Block index cut short");
  const text = new TextDecoder().decode(new Uint8Array(file, HEAD, end - HEAD));
  const set = JSON.parse(text) as { asset?: { extras?: { schema?: string } }; root?: Tile };
  if (set.asset?.extras?.schema !== "blocks/1" || !set.root) throw Error("Unknown block set");
  const blocks: Block[] = [];
  const queue: [Tile, number][] = [[set.root, -1]];
  for (const [tile, parent] of queue) {
    const { at, gpuBytes = 0, textures = [] } = tile.content?.extras ?? {};
    if (at?.length !== 2 || !at.every((v) => Number.isSafeInteger(v) && v >= 0) || !at[1])
      throw Error("Block without a place in the file");
    const id = blocks.length;
    const above = blocks[parent];
    above?.children.push(id);
    const pictures = textures.reduce((sum, p) => sum + pictureBytes(p, true), 0);
    blocks.push({
      id,
      parent,
      children: [],
      // Never coarser than what it replaces.
      error: Math.min(Math.max(0, Number(tile.geometricError) || 0), above?.error ?? Infinity),
      box: bounds(tile.boundingVolume?.box),
      geometry: Math.max(0, gpuBytes - pictures),
      pictures: textures,
      start: end + at[0],
      length: at[1],
    });
    for (const child of tile.children ?? []) queue.push([child, id]);
  }
  return blocks;
}
