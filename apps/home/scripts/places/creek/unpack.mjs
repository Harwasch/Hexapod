import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { decode } from "../../../src/mesh.js";

const { meta, geometry } = decode(new Uint8Array(gunzipSync(readFileSync(process.argv[2]))).buffer);
process.stdout.write(JSON.stringify(meta) + "\n");
process.stdout.write(new Uint8Array(geometry));
