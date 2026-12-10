#!/usr/bin/env node
/**
 * Finds ffmpeg for the film tools: `$FFMPEG`, then the one on PATH, then the static build in
 * ~/.cache/ffmpeg-static. `node tools/film/encode/ffmpeg.mjs --fetch` downloads the official
 * static build (FFmpeg-Builds, linked from ffmpeg.org/download.html), checks its sha256 against
 * the release's checksums.sha256 and extracts only `ffmpeg` and `ffprobe`; nothing else from the
 * archive is run.
 */
import { execFileSync, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const STATIC_DIR = join(homedir(), ".cache", "ffmpeg-static");
const RELEASE = "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/latest";
const ARCHIVE = "ffmpeg-n9.1-latest-linux64-gpl-9.1.tar.xz";

export function findFfmpeg() {
  if (process.env.FFMPEG) return process.env.FFMPEG;
  const onPath = spawnSync("ffmpeg", ["-version"], { stdio: "ignore" });
  if (onPath.status === 0) return "ffmpeg";
  const local = join(STATIC_DIR, "ffmpeg");
  if (existsSync(local)) return local;
  throw new Error(
    "ffmpeg not found: install it, set FFMPEG, or run `node tools/film/encode/ffmpeg.mjs --fetch`",
  );
}

async function download(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  return Buffer.from(await response.arrayBuffer());
}

async function fetchStatic() {
  const dl = join(homedir(), ".cache", "ffmpeg-static-dl");
  mkdirSync(dl, { recursive: true });
  mkdirSync(STATIC_DIR, { recursive: true });
  const sums = (await download(`${RELEASE}/checksums.sha256`)).toString("utf8");
  const want = sums
    .split("\n")
    .find((line) => line.trim().endsWith(ARCHIVE))
    ?.split(/\s+/)[0];
  if (!want) throw new Error(`${ARCHIVE} is not in checksums.sha256`);
  const archive = await download(`${RELEASE}/${ARCHIVE}`);
  const got = createHash("sha256").update(archive).digest("hex");
  if (got !== want) throw new Error(`sha256 mismatch: want ${want}, got ${got}`);
  const path = join(dl, ARCHIVE);
  writeFileSync(path, archive);
  execFileSync(
    "tar",
    [
      "-xJf",
      path,
      "-C",
      STATIC_DIR,
      "--wildcards",
      "*/bin/ffmpeg",
      "*/bin/ffprobe",
      "--strip-components=2",
    ],
    { stdio: "inherit" },
  );
  console.info(`sha256 ${got} verified; ffmpeg in ${STATIC_DIR}`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  if (process.argv.includes("--fetch")) await fetchStatic();
  else console.info(findFfmpeg());
}
