// Indexed PNGs keep a full set of 2x proofs small. Split the most populous
// colour ranges first, reserving a separate entry for the cutaway background.
import { crc32, deflateSync } from "node:zlib";
import { writeFile } from "node:fs/promises";

function word(value) {
  const b = Buffer.alloc(4);
  b.writeUInt32BE(value);
  return b;
}
function chunk(name, data = Buffer.alloc(0)) {
  const body = Buffer.concat([Buffer.from(name), data]);
  return Buffer.concat([word(data.length), body, word(crc32(body))]);
}
export function paletteFor(rgba) {
  const count = new Uint32Array(1 << 18);
  const key = (i) => ((rgba[i] >> 2) << 12) | ((rgba[i + 1] >> 2) << 6) | (rgba[i + 2] >> 2);
  const totals = [0, 1, 2].map(() => new Uint32Array(count.length));
  for (let i = 0; i < rgba.length; i += 4) {
    if (!rgba[i + 3]) continue;
    const k = key(i);
    count[k]++;
    for (let j = 0; j < 3; j++) totals[j][k] += rgba[i + j];
  }
  function box(keys) {
    const low = [64, 64, 64],
      high = [0, 0, 0];
    let size = 0;
    for (const k of keys) {
      size += count[k];
      for (let i = 0; i < 3; i++) {
        const c = (k >> (6 * i)) & 63;
        low[i] = Math.min(low[i], c);
        high[i] = Math.max(high[i], c);
      }
    }
    const ranges = high.map((c, i) => c - low[i]);
    const range = Math.max(...ranges);
    return { keys, size, score: range * Math.pow(size, 0.32), shift: ranges.indexOf(range) * 6 };
  }
  const boxes = [box(Array.from(count.keys()).filter((k) => count[k]))];
  while (boxes.length < 255) {
    boxes.sort((a, b) => a.score - b.score);
    const { keys, shift, size, score } = boxes.at(-1);
    if (!score) break;
    boxes.pop();
    keys.sort((a, b) => ((a >> shift) & 63) - ((b >> shift) & 63));
    let half = size / 2,
      i = 0;
    while (i < keys.length - 1 && half > 0) half -= count[keys[i++]];
    boxes.push(box(keys.slice(0, i)), box(keys.slice(i)));
  }
  const index = new Uint8Array(count.length),
    palette = [0, 0, 0];
  boxes.forEach(({ keys, size }, i) => {
    for (const k of keys) index[k] = i + 1;
    for (const channel of totals)
      palette.push(Math.round(keys.reduce((s, k) => s + channel[k], 0) / size));
  });
  return { index, palette };
}
export function print(path, width, height, rgba, colors = paletteFor(rgba)) {
  const { index, palette } = colors;
  const key = (i) => ((rgba[i] >> 2) << 12) | ((rgba[i + 1] >> 2) << 6) | (rgba[i + 2] >> 2);
  const rows = Buffer.alloc((width + 1) * height);
  for (let y = 0, i = 0; y < height; y++)
    for (let x = 1; x <= width; x++, i += 4)
      if (rgba[i + 3]) rows[y * (width + 1) + x] = index[key(i)];
  return writeFile(
    path,
    Buffer.concat([
      Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
      chunk("IHDR", Buffer.concat([word(width), word(height), Buffer.from([8, 3, 0, 0, 0])])),
      chunk("PLTE", Buffer.from(palette)),
      chunk("tRNS", Buffer.from([0])),
      chunk("IDAT", deflateSync(rows, { level: 9 })),
      chunk("IEND"),
    ]),
  );
}
