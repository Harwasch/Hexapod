// Packs the design's 3D data (JSON with base64 geometry) into models/**/*.mesh, and copies its
// pictures. Every file is unpacked again and compared before it is kept.
//   node scripts/pack.mjs <folder with the design's data/>
import { cpSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, extname, join, relative } from "node:path";
import { gunzipSync, gzipSync } from "node:zlib";
import { decode, encode } from "../src/mesh.js";

const from = process.argv[2];
if (!from) throw new Error("name the folder that holds the design's data");
const to = join(import.meta.dirname, "../models");
let before = 0;
let after = 0;
for (const entry of readdirSync(from, { recursive: true, withFileTypes: true })) {
  if (!entry.isFile()) continue;
  const path = join(entry.parentPath, entry.name);
  const target = join(to, relative(from, path));
  mkdirSync(dirname(target), { recursive: true });
  if (extname(path) !== ".json") {
    cpSync(path, target);
    continue;
  }
  const source = readFileSync(path);
  const { bytes, ...meta } = JSON.parse(source.toString());
  const raw = new Uint8Array(Buffer.from(bytes, "base64"));
  const packed = gzipSync(encode(meta, raw.buffer), { level: 9 });
  const plain = gunzipSync(packed);
  const back = decode(plain.buffer.slice(plain.byteOffset, plain.byteOffset + plain.byteLength));
  if (Buffer.compare(Buffer.from(back.geometry), Buffer.from(raw)) !== 0)
    throw new Error(`${path} does not survive packing`);
  writeFileSync(target.replace(/\.json$/, ".mesh"), packed);
  before += source.length;
  after += packed.length;
}
console.info(`3D files: ${(before / 1e6).toFixed(1)} MB to ${(after / 1e6).toFixed(1)} MB`);
