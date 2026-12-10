#!/usr/bin/env node
/**
 * Placeholder frames until the renders land: the hillside poster panned slowly, a moving
 * gradient over it and the frame's chapter and index printed on it. The poster gives each frame
 * the detail of a real one, so the encoded sizes are realistic at full size.
 *
 *   node tools/film/encode/placeholder.mjs [--size full|low|tiny] [--frames <dir>]
 *
 * Writes <frames>/<crop>/<chapter>/NNNN.png (local frame index from 0), the layout the renders
 * use, with the chapter frame counts of timeline/out/timeline.json when it exists, else the
 * guess in chapters.mjs.
 */
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { CROPS, GUESS, withStarts } from "./chapters.mjs";
import { findFfmpeg } from "./ffmpeg.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, "../../..");
const arg = (name, fallback) => {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 ? process.argv[i + 1] : fallback;
};
const SCALE = { full: 1, low: 1 / 6, tiny: 1 / 16 };
const size = arg("size", "full");
const scale = SCALE[size];
if (!scale) throw new Error(`--size: one of ${Object.keys(SCALE).join(", ")}`);
const framesDir = arg("frames", join(homedir(), ".cache", "hex-film", "frames"));
const timelinePath = join(repo, "tools/film/timeline/out/timeline.json");
const chapters = withStarts(
  existsSync(timelinePath) ? JSON.parse(readFileSync(timelinePath, "utf8")).chapters : GUESS,
);
const ffmpeg = findFfmpeg();
const font = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf";

function run(args) {
  return new Promise((ok, fail) => {
    const child = spawn(ffmpeg, args, { stdio: ["ignore", "ignore", "pipe"] });
    let err = "";
    child.stderr.on("data", (d) => (err += d));
    child.on("exit", (code) =>
      code === 0 ? ok() : fail(new Error(`ffmpeg ${code}: ${err.slice(-800)}`)),
    );
  });
}

for (const [crop, full] of Object.entries(CROPS)) {
  const w = Math.max(16, Math.round((full.width * scale) / 2) * 2);
  const h = Math.max(16, Math.round((full.height * scale) / 2) * 2);
  const poster = join(repo, `apps/web/public/lab/hillside-${crop}.webp`);
  for (const c of chapters) {
    // A held frame borrowed from another chapter is not rendered (timeline: map = overview's last).
    if (c.source !== undefined) continue;
    const out = join(framesDir, crop, c.id);
    if (existsSync(out)) rmSync(out, { recursive: true });
    mkdirSync(out, { recursive: true });
    const text = Math.max(10, Math.round(h / 14));
    const filter = [
      `[0]scale=${Math.round(w * 1.25)}:${Math.round(h * 1.25)}:force_original_aspect_ratio=increase,` +
        `crop=${w}:${h}:x='(iw-${w})*(0.5+0.5*sin((n+${c.start})/60))':y='(ih-${h})*(0.5+0.5*cos((n+${c.start})/90))'[base]`,
      `[1]format=rgba[grad]`,
      `[base][grad]blend=all_mode=softlight:all_opacity=0.55,` +
        `drawtext=fontfile=${font}:text='${c.id} %{eif\\:n\\:d\\:4}  g%{eif\\:n+${c.start}\\:d\\:4}':` +
        `x=${Math.round(text / 2)}:y=h-${Math.round(text * 1.6)}:fontsize=${text}:fontcolor=white:box=1:boxcolor=black@0.5`,
    ].join(";");
    await run([
      "-hide_banner",
      "-y",
      "-loop",
      "1",
      "-framerate",
      "24",
      "-i",
      poster,
      "-f",
      "lavfi",
      "-i",
      `gradients=s=${w}x${h}:c0=0xff3d8b:c1=0x2a2217:c2=0xe4c46a:n=3:speed=0.02:r=24:seed=${c.start + 1}`,
      "-filter_complex",
      filter,
      "-frames:v",
      String(c.frames),
      "-start_number",
      "0",
      join(out, "%04d.png"),
    ]);
    console.info(`${crop}/${c.id}: ${readdirSync(out).length} frames ${w}x${h}`);
  }
}
