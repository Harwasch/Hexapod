// From the repo root: node apps/web/scripts/scan-guide.mjs [--headed]
// Bundle in memory so the demo needs neither a camera nor a running site.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";
import { chromium } from "@playwright/test";
import { build } from "vite";
import { decode } from "../../home/src/mesh.js";

const web = fileURLToPath(new URL("../", import.meta.url));
const home = fileURLToPath(new URL("../../home/", import.meta.url));
const headed = process.argv.includes("--headed");
const entry = web + "scan-guide-demo.tsx";
const [bundle] = await build({
  configFile: false,
  envDir: false,
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  root: web,
  plugins: [
    {
      name: "scan-guide-demo",
      resolveId: (id) => (id === entry ? entry : null),
      load: (id) =>
        id === entry
          ? `
            import React from "react";
            import { createRoot } from "react-dom/client";
            import { flushSync } from "react-dom";
            import { X } from "lucide-react";
            import "./src/capture/capture.css";
            import { ScanGuide } from "./src/capture/ScanGuide";

            const root = createRoot(document.getElementById("root"));
            window.show = ({ time, ...props }) => flushSync(() => root.render(
              <div className="cap walks" data-recording>
                <video aria-label="Simulated" style={{ filter: props.tooDark ? "brightness(.15)" : "none" }} />
                <a className="cap-close" aria-label="Close"><X /></a>
                <div className="cap-meter">
                  <button aria-label="Scan quality">
                    <svg viewBox="0 0 28 20">
                      {[0,1,2,3].map(i => <rect key={i} x={i*7+1} y={14-i*4} width="5" height={6+i*4} rx="1" className={i<3?"on":""}/>)}
                    </svg>
                  </button>
                </div>
                <div className="cap-clock">{time}</div>
                <ScanGuide recording {...props} />
                <button className="cap-record on" aria-label="Stop"><span /></button>
              </div>
            ));
          `
          : null,
    },
  ],
  build: { write: false, lib: { entry, formats: ["iife"], name: "Demo" } },
});
const browser = await chromium.launch({
  headless: !headed,
  args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
});
try {
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    reducedMotion: headed ? "no-preference" : "reduce",
  });
  page.on("pageerror", (error) => console.error(error.message));
  await page.setContent('<title>Simulated scan</title><div id="root"></div>');
  for (const file of bundle.output) {
    if (file.type === "chunk") await page.addScriptTag({ content: file.code });
    else if (file.fileName.endsWith(".css")) await page.addStyleTag({ content: file.source });
  }
  // Use the home page's furnished room as a simulated viewfinder.
  await page.addScriptTag({ path: home + "src/place.js" });
  const { meta, geometry } = decode(gunzipSync(readFileSync(home + "models/dec.mesh")).buffer);
  await page.evaluate(
    async ({ meta, bytes, texture }) => {
      const { Engine, viewProj } = window.Place;
      const canvas = document.createElement("canvas");
      const engine = new Engine(canvas.getContext("webgl"), canvas);
      const image = new Image();
      image.src = "data:image/webp;base64," + texture;
      await image.decode();
      engine.addState("room", meta, Uint8Array.fromBase64(bytes).buffer, image);
      window.preview = (heading) => {
        const [w, h] = innerWidth > innerHeight ? [690, 390] : [390, 666];
        if (canvas.width !== w) {
          canvas.width = w;
          canvas.height = h;
        }
        engine.begin(w, h);
        // Compress only the backdrop's pan to keep the cutaway's open walls out of frame.
        const angle = ((heading / 8 - 51) * Math.PI) / 180;
        engine.draw(
          "room",
          viewProj(
            [3.5, 1, 1.42],
            [3.5 + Math.sin(angle), 1 + Math.cos(angle), 1.02],
            w > h ? 0.7 : 1.25,
            w / h,
            0.05,
            10,
          ),
          { pov: 1, rag: 0 },
        );
        document.querySelector("video").poster = canvas.toDataURL();
      };
    },
    {
      meta,
      bytes: Buffer.from(geometry).toString("base64"),
      texture: readFileSync(home + "models/dec-2048.webp", "base64"),
    },
  );
  const base = {
    time: "0:00",
    heading: 0,
    pitch: 0,
    track: "good",
    turnRate: 0,
    placed: 0,
    tooDark: false,
  };
  async function show(props, name) {
    await page.evaluate((sample) => window.show(sample), { ...base, ...props });
    if (headed || name)
      await page.evaluate((heading) => window.preview(heading), props.heading ?? 0);
    if (headed) await page.waitForTimeout(name ? 1400 : 50);
    if (!name) return;
    await page.screenshot({ path: web + "e2e/screenshots/scan-guide/" + name + ".png" });
  }
  await show({ track: "starting" }, "starting");
  await show({ time: "0:02", placed: 3 }, "working");
  for (let heading = 2; heading < 150; heading += 2)
    await show({
      heading,
      time: "0:0" + (2 + Math.floor(heading / 30)),
      placed: 3 + Math.floor(heading / 5),
      turnRate: 30,
    });
  await show({ time: "0:07", heading: 150, placed: 33 }, "coverage");
  await show({ time: "0:08", heading: 188, placed: 34, turnRate: 68 }, "too-fast");
  const lost = { time: "0:09", heading: 225, placed: 34, track: "lost" };
  await show(lost, "lost");
  await show({ time: "0:10", heading: 150, placed: 34, tooDark: true }, "too-dark");
  await page.setViewportSize({ width: 844, height: 390 });
  await show(lost, "landscape");

  // The operating button stays centered inside the ring and receives the tap.
  for (const [width, height] of [
    [360, 740],
    [430, 932],
    [844, 390],
    [740, 360],
    [430, 360],
    [360, 320],
  ]) {
    await page.setViewportSize({ width, height });
    assert.ok(
      await page.evaluate(() => {
        const stop = document.querySelector(".cap-record");
        const dial = document.querySelector(".scan-guide-ring").getBoundingClientRect();
        const cue = document.querySelector(".scan-guide-cue").getBoundingClientRect();
        const rect = stop.getBoundingClientRect();
        const clock = document.querySelector(".cap-clock").getBoundingClientRect();
        const meter = document.querySelector(".cap-meter button").getBoundingClientRect();
        const x = rect.left + rect.width / 2,
          y = rect.top + rect.height / 2;
        return (
          x === dial.left + dial.width / 2 &&
          y === dial.top + dial.height / 2 &&
          stop.contains(document.elementFromPoint(x, y)) &&
          clock.right < meter.left &&
          cue.top >= 0 &&
          cue.bottom < dial.top &&
          dial.bottom <= innerHeight &&
          dial.right <= innerWidth
        );
      }),
      `Guide layout at ${width}x${height}`,
    );
  }
} finally {
  await browser.close();
}
