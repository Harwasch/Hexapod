import { readFileSync, writeFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { encode } from "../../../src/mesh.js";

const input = readFileSync(0);
const split = input.indexOf(10);
const meta = JSON.parse(input.subarray(0, split));
const raw = new Uint8Array(input.subarray(split + 1));
writeFileSync(process.argv[2], gzipSync(encode(meta, raw.buffer), { level: 9 }));
