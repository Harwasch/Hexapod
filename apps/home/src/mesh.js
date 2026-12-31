// The packed 3D files (models/**/*.mesh): gzip of [u32 header length][JSON header][streams].
// Every stream is one vertex attribute or the index list. Values are stored as the difference to
// the one before, zigzagged, and the bytes of equal weight sit together, which is what makes gzip
// shrink them to about a third. scripts/pack.mjs writes them, with `encode` below.

/** @typedef {{ size: 1 | 2 | 4, comps: number, count: number }} Stream */

const VIEW = { 1: Uint8Array, 2: Uint16Array, 4: Uint32Array };

/** A place's own files hold position, texture position and 32-bit indices; the rest are kits. */
export const layout = (
  /** @type {{ verts: number, idx: number, studio?: number, parts: unknown }} */ meta,
) =>
  Array.isArray(meta.parts)
    ? [
        { size: 2, comps: 3, count: meta.verts },
        { size: 2, comps: 2, count: meta.verts },
        { size: 4, comps: 1, count: meta.idx },
      ]
    : [
        { size: 2, comps: 4, count: meta.verts },
        { size: 1, comps: 4, count: meta.verts },
        // Studio kits keep the 16-byte vertex budget. The fourth position
        // component holds visibility, normal.w selects the coating and a UV
        // pair replaces the legacy RGBA stream.
        meta.studio === 1
          ? { size: 2, comps: 2, count: meta.verts }
          : { size: 1, comps: 4, count: meta.verts },
        { size: 2, comps: 1, count: meta.idx },
      ];

const bytesOf = (/** @type {Stream} */ s) => s.size * s.comps * s.count;

/** Header and raw geometry to the bytes that get gzipped. */
export function encode(meta, raw) {
  const header = new TextEncoder().encode(JSON.stringify(meta));
  const streams = layout(meta);
  const total = streams.reduce((sum, s) => sum + bytesOf(s), 0);
  if (total !== raw.byteLength)
    throw new Error(`geometry is ${raw.byteLength} bytes, not the ${total} its header names`);
  const out = new Uint8Array(4 + header.length + total);
  new DataView(out.buffer).setUint32(0, header.length, true);
  out.set(header, 4);
  let from = 0;
  let to = 4 + header.length;
  for (const s of streams) {
    const values = new VIEW[s.size](raw.slice(from, from + bytesOf(s)));
    const bits = s.size * 8;
    const n = s.count;
    for (let c = 0; c < s.comps; c++) {
      let last = 0;
      for (let i = 0; i < n; i++) {
        const v = values[i * s.comps + c];
        const d = ((v - last) << (32 - bits)) >> (32 - bits);
        const z = (d << 1) ^ (d >> 31);
        for (let b = 0; b < s.size; b++) out[to + b * n + i] = z >>> (b * 8);
        last = v;
      }
      to += n * s.size;
    }
    from += bytesOf(s);
  }
  return out;
}

/** The other way round: `{ meta, geometry }`, the geometry laid out as the engine uploads it. */
export function decode(packed) {
  const length = new DataView(packed).getUint32(0, true);
  const meta = JSON.parse(new TextDecoder().decode(new Uint8Array(packed, 4, length)));
  const src = new Uint8Array(packed, 4 + length);
  const streams = layout(meta);
  const geometry = new ArrayBuffer(streams.reduce((sum, s) => sum + bytesOf(s), 0));
  if (src.length !== geometry.byteLength) throw new Error("incorrect geometry length");
  let from = 0;
  let to = 0;
  for (const s of streams) {
    const n = s.count;
    const { size, comps } = s;
    // Into its own buffer first: a stream may start where its number type can't be addressed.
    const values = new VIEW[size](n * comps);
    for (let c = 0; c < comps; c++) {
      let last = 0;
      for (let i = 0; i < n; i++) {
        let z = src[from + i];
        for (let b = 1; b < size; b++) z |= src[from + b * n + i] << (b * 8);
        last += (z >>> 1) ^ -(z & 1);
        values[i * comps + c] = last;
      }
      from += n * size;
    }
    new Uint8Array(geometry).set(new Uint8Array(values.buffer), to);
    to += bytesOf(s);
  }
  return { meta, geometry };
}

/** Loads one packed file. */
export async function fetchMesh(url) {
  const answer = await fetch(url);
  if (!answer.ok || !answer.body) throw new Error(`${url}: ${answer.status}`);
  const open = answer.body.pipeThrough(new DecompressionStream("gzip"));
  return decode(await new Response(open).arrayBuffer());
}
