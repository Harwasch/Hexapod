import { HEAD, MAGIC, type Picture } from "./pack";

/** Test fixture: a block file from a tree of GLBs. Nothing in the app imports it. */
export interface Part {
  /** min xyz, max xyz, Y up. */
  box: [number, number, number, number, number, number];
  error: number;
  glb: Uint8Array;
  pictures?: Picture[];
  gpuBytes?: number;
  children?: Part[];
}
export function pack(root: Part): ArrayBuffer {
  const bodies: Uint8Array[] = [];
  const places = new Map<Part, [number, number]>();
  let length = 0;
  // Level by level, so that the parts of one block lie side by side.
  const queue = [root];
  for (const p of queue) {
    places.set(p, [length, p.glb.byteLength]);
    bodies.push(p.glb);
    length += p.glb.byteLength;
    queue.push(...(p.children ?? []));
  }
  const tile = (p: Part): object => {
    const at = places.get(p);
    const [x0, y0, z0, x1, y1, z1] = p.box;
    const centre = [(x0 + x1) / 2, -(z0 + z1) / 2, (y0 + y1) / 2];
    const half = [(x1 - x0) / 2, 0, 0, 0, (z1 - z0) / 2, 0, 0, 0, (y1 - y0) / 2];
    return {
      boundingVolume: { box: [...centre, ...half] },
      geometricError: p.error,
      content: { extras: { at, gpuBytes: p.gpuBytes ?? 0, textures: p.pictures ?? [] } },
      ...(p.children ? { children: p.children.map(tile) } : {}),
    };
  };
  const tree = tile(root);
  const index = new TextEncoder().encode(
    JSON.stringify({ asset: { version: "1.1", extras: { schema: "blocks/1" } }, root: tree }),
  );
  const out = new Uint8Array(HEAD + index.byteLength + length);
  const view = new DataView(out.buffer);
  view.setUint32(0, MAGIC, true);
  view.setUint32(4, 1, true);
  view.setUint32(8, index.byteLength, true);
  out.set(index, HEAD);
  let at = HEAD + index.byteLength;
  for (const body of bodies) {
    out.set(body, at);
    at += body.byteLength;
  }
  return out.buffer;
}
