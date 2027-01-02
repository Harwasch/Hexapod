// Fixed frame intervals keep the timing independent of software capture speed.
import { preview } from "./screen-preview.mjs";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { stat, readdir } from "node:fs/promises";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
const cache = process.env.PLAYWRIGHT_BROWSERS_PATH || homedir() + "/.cache/ms-playwright";
const tool = (await readdir(cache))
  .filter((name) => name.startsWith("ffmpeg-"))
  .sort()
  .at(-1);
const output = fileURLToPath(new URL("flight-screen/a2.webm", import.meta.url));
const fps = 24;

// Show the last few patches of texture arriving before the prompt.
// Keep the same surface shading and restore the exact canvas when finished.
function prepareReveal() {
  const c = document.querySelector("canvas"),
    ctx = c.getContext("2d", { willReadFrequently: true });
  const { width: w, height: h } = c;
  const rgb = ctx.getImageData(0, 0, w, h);
  const mesh = ctx.getImageData(0, 0, w, h);
  const patches = Array.from({ length: 48 }, () => []);
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const i = 4 * (y * w + x),
        u = x / w,
        v = y / h;
      const chunk = Math.sin(23 * Math.floor(x / 23) + 17 * Math.floor(y / 20));
      const edge =
        u + 1.65 * v + 0.026 * chunk + 0.04 * Math.sin(41 * v) + 0.018 * Math.cos(89 * u);
      if (edge < 0.89 || edge > 1.85) continue;
      const [r, g, b] = [rgb.data[i], rgb.data[i + 1], rgb.data[i + 2]];
      if (Math.max(r, g, b) - Math.min(r, g, b) < 18) continue;
      const lum = 70 + 0.46 * (0.3 * r + 0.6 * g + 0.1 * b) + 6 * chunk;
      mesh.data[i] = lum;
      mesh.data[i + 1] = lum + 6;
      mesh.data[i + 2] = lum + 10;
      patches[Math.floor((edge - 0.89) * 50)].push(i);
    }
  ctx.putImageData(mesh, 0, 0);
  window.reveal = (k) => {
    for (const i of patches[k]) for (let p = 0; p < 3; p++) mesh.data[i + p] = rgb.data[i + p];
    ctx.putImageData(mesh, 0, 0);
  };
}
await preview(async (page, open) => {
  await open("a2", [393, 852], "explore", false, false, "&film");
  const camera = await page.locator("canvas").getAttribute("data-camera");
  const encoder = spawn(
    "taskset",
    [
      "-c",
      "0,1",
      "nice",
      "-n",
      "15",
      cache + "/" + tool + "/ffmpeg-linux",
      "-loglevel",
      "error",
      "-f",
      "image2pipe",
      "-framerate",
      String(fps),
      "-vcodec",
      "mjpeg",
      "-i",
      "pipe:0",
      "-an",
      "-c:v",
      "libvpx",
      "-threads",
      "2",
      "-deadline",
      "good",
      "-cpu-used",
      "5",
      "-b:v",
      "1250k",
      "-pix_fmt",
      "yuv420p",
      "-y",
      output,
    ],
    { stdio: ["pipe", "ignore", "inherit"] },
  );
  const done = once(encoder, "close");
  let frames = 0;
  async function hold(n) {
    const jpeg = await page.screenshot({ type: "jpeg", scale: "css", quality: 96 });
    for (let i = 0; i < n; i++) if (!encoder.stdin.write(jpeg)) await once(encoder.stdin, "drain");
    frames += n;
  }
  async function card(id) {
    await page.evaluate((id) => (location.hash = id), id);
    await page.waitForSelector("article");
    assert.equal(await page.locator("canvas").getAttribute("data-camera"), camera);
    for (let i = 1; i <= 12; i++) {
      await page.evaluate(
        (t) => {
          const style = document.querySelector("article").style;
          style.opacity = t;
          style.transform = "translateY(" + 12 * (1 - t) + "px)";
        },
        1 - (1 - i / 12) ** 3,
      );
      await hold(1);
    }
  }
  async function press(name, next) {
    const button = page.locator('[data-action="' + name + '"]');
    for (let i = 1; i <= 6; i++) {
      await button.evaluate((b, t) => {
        b.style.boxShadow = "inset 0 0 0 2px #8bfff0";
        b.style.filter = "brightness(" + (1 + 0.65 * Math.sin(t * Math.PI)) + ")";
      }, i / 6);
      await hold(1);
    }
    await button.click();
    if (next) {
      assert.match(await page.locator(".notice").innerText(), /requested/);
      await hold(30);
      await page.waitForSelector('[data-flight="' + next + '"]');
    }
    console.log(name, frames / fps, "s");
  }
  try {
    await page.evaluate(prepareReveal);
    await hold(6);
    for (let k = 0; k < 48; k++) {
      await page.evaluate((i) => {
        window.reveal(i);
        window.drawFlightFrame(0, 0.3 + i / 24);
      }, k);
      await hold(1);
    }
    await hold(6);
    await card("question");
    await hold(48);
    await press("yes");
    await hold(30);
    await press("pause", "paused");
    await hold(42);
    await press("resume", "explore");
    await hold(30);
    await press("home", "home");
    await hold(12);
    for (let k = 1; k <= 72; k++) {
      await page.evaluate((t) => window.drawFlightFrame(t * t * (3 - 2 * t), 0.3 + 3 * t), k / 72);
      await hold(1);
    }
    await card("clear");
    assert.equal(
      await page
        .locator("article")
        .innerText()
        .then((t) => t.startsWith("Clear to land?")),
      true,
    );
    await hold(20 * fps - frames);
    assert.equal(frames, 480);
  } finally {
    encoder.stdin.end();
    const [code] = await done;
    assert.equal(code, 0);
  }
  const { size } = await stat(output);
  console.log(frames, "silent frames", size, "bytes");
  assert.ok(size < 8_000_000);
});
