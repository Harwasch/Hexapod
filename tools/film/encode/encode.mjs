#!/usr/bin/env node
/**
 * Encodes the rendered frames into what the player fetches (apps/web/src/lab/film/media.ts).
 *
 *   node tools/film/encode/encode.mjs [--frames <dir>] [--out <dir>] [--formats avif,webp]
 *        [--width <px>] [--jobs 4] [--no-poster] [--poster-dir <dir>]
 *
 * In:  <frames>/<crop>/<chapter>/NNNN.png (default ~/.cache/hex-film/frames), sorted by name.
 * Out: <out>/manifest.json, <out>/p/<crop>/<chapter>-<phase>.<hash>.<fmt>pack,
 *      <out>/p/film.<hash>.json (default apps/web/public/film), and the opening frame as the
 *      page's poster, <poster-dir>/hillside-<crop>.webp (default apps/web/public/lab): the LCP
 *      image and the film's first frame are the same picture.
 *
 * Every frame is one still image: AVIF (libaom, 8-bit 4:2:0) and WebP. A chapter's frames go
 * out as three packs, concatenated images indexed in the manifest, so a chapter is three
 * requests and not hundreds: phase 0 holds every 4th frame, phase 1 the frames between those,
 * phase 2 the odd ones. The player loads phase 0 first (a 6 fps sketch of the chapter), then
 * fills in. Pack names carry a content hash, so infra/pages/_headers can cache them for a year.
 *
 * Encoded frames are cached under ~/.cache/hex-film/encoded by source path and settings, so a
 * rerun after new renders only encodes what changed.
 */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { CROPS, GUESS, withStarts } from "./chapters.mjs";
import { findFfmpeg } from "./ffmpeg.mjs";
import { fromTimeline, placeholder } from "./film-data.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, "../../..");
const args = process.argv.slice(2);
const arg = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : fallback;
};
const framesDir = resolve(arg("frames", join(homedir(), ".cache", "hex-film", "frames")));
const outDir = resolve(arg("out", join(repo, "apps/web/public/film")));
const formats = arg("formats", "avif,webp").split(",");
const jobs = Math.min(4, Number(arg("jobs", "4")));
const maxWidth = arg("width") ? Number(arg("width")) : undefined;
const poster = !args.includes("--no-poster");
const posterDir = resolve(arg("poster-dir", join(repo, "apps/web/public/lab")));
const cache = join(homedir(), ".cache", "hex-film", "encoded");
const ffmpeg = findFfmpeg();

/** Quality per format: AVIF crf 32 and WebP q 62 look alike on the hillside (grass, sky). */
const CODEC = {
  avif: [
    "-c:v",
    "libaom-av1",
    "-still-picture",
    "1",
    "-crf",
    "32",
    "-cpu-used",
    "6",
    "-row-mt",
    "1",
    "-pix_fmt",
    "yuv420p",
    "-f",
    "avif",
  ],
  webp: ["-c:v", "libwebp", "-quality", "62", "-compression_level", "4", "-f", "webp"],
};
/** Phase of a chapter-local frame: 0 every 4th, 1 the even ones between, 2 the odd ones. */
const phaseOf = (f) => (f % 4 === 0 ? 0 : f % 2 === 0 ? 1 : 2);

function run(argv) {
  return new Promise((ok, fail) => {
    const child = spawn(ffmpeg, argv, { stdio: ["ignore", "ignore", "pipe"] });
    let err = "";
    child.stderr.on("data", (d) => (err += d));
    child.on("exit", (code) =>
      code === 0 ? ok() : fail(new Error(`ffmpeg ${code}: ${err.slice(-800)}`)),
    );
  });
}

async function pool(tasks, n) {
  let next = 0;
  const worker = async () => {
    while (next < tasks.length) await tasks[next++]();
  };
  await Promise.all(Array.from({ length: n }, worker));
}

const hash = (buf) => createHash("sha256").update(buf).digest("hex").slice(0, 10);
const scaleArgs = (width) => (width ? ["-vf", `scale='min(${width},iw)':-2:flags=lanczos`] : []);

const timelineDir = join(repo, "tools/film/timeline/out");
const timeline = existsSync(join(timelineDir, "timeline.json"))
  ? JSON.parse(readFileSync(join(timelineDir, "timeline.json"), "utf8"))
  : null;
const world = existsSync(join(timelineDir, "world.json"))
  ? JSON.parse(readFileSync(join(timelineDir, "world.json"), "utf8"))
  : null;
const data = timeline && world ? fromTimeline(timeline, world) : placeholder(GUESS);
const chapters = timeline ? data.chapters : withStarts(GUESS);

rmSync(join(outDir, "p"), { recursive: true, force: true });
mkdirSync(join(outDir, "p"), { recursive: true });
const dataJson = JSON.stringify(data);
const dataName = `p/film.${hash(dataJson)}.json`;
writeFileSync(join(outDir, dataName), dataJson);

const manifest = {
  version: 1,
  fps: data.fps,
  placeholder: !timeline || undefined,
  chapters,
  data: dataName,
  crops: {},
};

for (const crop of Object.keys(CROPS)) {
  const sources = {};
  for (const c of chapters) {
    if (c.source !== undefined) continue;
    const dir = join(framesDir, crop, c.id);
    const files = existsSync(dir)
      ? readdirSync(dir)
          .filter((f) => /^\d+\.png$/.test(f))
          .sort()
      : [];
    if (files.length !== c.frames)
      throw new Error(`${dir}: ${files.length} frames, the timeline says ${c.frames}`);
    sources[c.id] = files.map((f) => join(dir, f));
  }
  // Held frames borrowed from another chapter: the source frame's own file.
  for (const c of chapters) {
    if (c.source === undefined) continue;
    const from = chapters.find((o) => c.source >= o.start && c.source < o.start + o.frames);
    const file = from && sources[from.id]?.[c.source - from.start];
    if (!file) throw new Error(`${c.id}: no frame ${c.source} to hold`);
    sources[c.id] = [file];
  }
  const entry = { formats: {}, bytes: {} };
  for (const format of formats) {
    const tasks = [];
    const encoded = {};
    for (const c of chapters) {
      encoded[c.id] = sources[c.id].map((src) => {
        const key = hash(
          `${src}:${statSync(src).mtimeMs}:${format}:${maxWidth}:${CODEC[format].join(" ")}`,
        );
        const target = join(cache, crop, format, `${key}.${format}`);
        if (!existsSync(target))
          tasks.push(async () => {
            mkdirSync(dirname(target), { recursive: true });
            await run([
              "-hide_banner",
              "-y",
              "-i",
              src,
              ...scaleArgs(maxWidth),
              ...CODEC[format],
              target,
            ]);
          });
        return target;
      });
    }
    await pool(tasks, jobs);
    console.info(`${crop} ${format}: ${tasks.length} encoded`);
    const packs = [];
    let bytes = 0;
    for (const c of chapters) {
      for (const phase of [0, 1, 2]) {
        const frames = encoded[c.id].map((_, f) => f).filter((f) => phaseOf(f) === phase);
        if (frames.length === 0) continue;
        const parts = frames.map((f) => readFileSync(encoded[c.id][f]));
        const body = Buffer.concat(parts);
        const url = `p/${crop}/${c.id}-${phase}.${hash(body)}.${format}pack`;
        mkdirSync(join(outDir, "p", crop), { recursive: true });
        writeFileSync(join(outDir, url), body);
        packs.push({ chapter: c.id, phase, url, frames, sizes: parts.map((p) => p.length) });
        bytes += body.length;
      }
    }
    entry.formats[format] = { packs };
    entry.bytes[format] = bytes;
  }
  const opening = sources[chapters[0].id][0];
  if (poster && opening) {
    const target = join(posterDir, `hillside-${crop}.webp`);
    await run([
      "-hide_banner",
      "-y",
      "-i",
      opening,
      ...scaleArgs(maxWidth),
      "-c:v",
      "libwebp",
      "-quality",
      "72",
      target,
    ]);
  }
  entry.width = CROPS[crop].width;
  entry.height = CROPS[crop].height;
  if (opening) {
    // Delivered size: the source PNG's own (IHDR), scaled to --width.
    const png = readFileSync(opening);
    const w = png.readUInt32BE(16);
    const h = png.readUInt32BE(20);
    const s = maxWidth && w > maxWidth ? maxWidth / w : 1;
    entry.width = Math.round(w * s);
    entry.height = Math.round((h * s) / 2) * 2;
  }
  manifest.crops[crop] = entry;
  console.info(
    `${crop}: ${Object.entries(entry.bytes)
      .map(([f, b]) => `${f} ${(b / 1e6).toFixed(2)} MB`)
      .join(", ")}`,
  );
}

writeFileSync(join(outDir, "manifest.json"), `${JSON.stringify(manifest)}\n`);
console.info(`wrote ${join(outDir, "manifest.json")}`);
