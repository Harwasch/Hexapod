// Run from apps/home against a local Vite on port 5298. Each place gets a
// fresh browser. Keep the whole page rendering while we time the Today view.
import { chromium } from "@playwright/test";
import assert from "node:assert/strict";

const local = "http://127.0.0.1:5298/";
const args = [
  "--use-gl=angle",
  "--use-angle=swiftshader",
  "--enable-unsafe-swiftshader",
  "--ignore-gpu-blocklist",
];

async function measure(place) {
  const browser = await chromium.launch({ args });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.route("**/*", (r) =>
      r.request().url().startsWith(local) ? r.continue() : r.abort(),
    );
    await page.route(/\/src\/site\.js\b/, async (r) => {
      const response = await r.fetch();
      const body =
        (await response.text()).replace(
          "function frame(now) {",
          "function frame(now) { if(!window.play){requestAnimationFrame(frame);return}",
        ) + "\nwindow.sample={views,load,time,get gl(){return E.gl}};";
      await r.fulfill({ response, body });
    });
    const early = [];
    page.on("request", (r) => {
      // Vite serves a JS module containing only the asset URL for ?import&url.
      const url = new URL(r.url());
      if (url.searchParams.has("import") && url.searchParams.has("url")) return;
      if (url.pathname.includes("/" + place)) early.push(r.url());
    });
    await page.goto(local);
    await page.waitForFunction(() => window.sample);
    assert.deepEqual(early, [], "loaded a place before selection");
    await page.evaluate((name) => document.querySelector('[data-p="' + name + '"]').click(), place);
    await page.waitForFunction((name) => window.Place.W.name === name, place);
    await page.evaluate(async () => {
      for (const key of ["dec", "mar", "jul", "eve", "sim", "bots", "drone"])
        await window.sample.load(key);
      const engine = window.Place.Engine.prototype;
      const draw = engine.begin;
      window.draws = 0;
      engine.begin = function (...params) {
        window.draws++;
        return draw.apply(this, params);
      };
    });
    for (const [width, height] of [
      [1440, 900],
      [390, 844],
    ]) {
      await page.setViewportSize({ width, height });
      await page.evaluate(() => {
        const r = document.querySelector("#c-time").getBoundingClientRect();
        window.scrollBy({ top: r.top + (r.height - innerHeight) / 2 - 26, behavior: "instant" });
      });
      await page.waitForFunction(() => window.sample.time.on);
      await page.evaluate(() => {
        const el = document.querySelector("#when");
        el.value = 2;
        el.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await page.evaluate(async () => {
        window.play = true;
        for (let i = 0; i < 6; i++) await new Promise((done) => requestAnimationFrame(done));
        window.play = false;
      });
      const metrics = await page.evaluate(async () => {
        const { gl, time, views } = window.sample;
        const ext = gl.getExtension("WEBGL_debug_renderer_info");
        const n = 30,
          next = () => new Promise((done) => requestAnimationFrame(done));
        window.play = true;
        const start = await next(),
          before = window.draws;
        let now;
        for (let i = 0; i < n; i++) now = await next();
        window.play = false;
        return {
          width: innerWidth,
          height: innerHeight,
          dpr: devicePixelRatio,
          canvas: [time.el.width, time.el.height],
          n,
          draws: window.draws - before,
          value: document.querySelector("#when").value,
          views: views.filter((v) => v.on).map((v) => v.el.id),
          renderer: ext && gl.getParameter(ext.UNMASKED_RENDERER_WEBGL),
          elapsed: now - start,
          fps: (1000 * n) / (now - start),
        };
      });
      assert.deepEqual(errors, []);
      assert.equal(metrics.draws, metrics.n);
      assert.equal(metrics.dpr, 1);
      assert.equal(metrics.value, "2");
      assert.ok(metrics.views.includes("c-time"));
      console.info(JSON.stringify({ place, version: browser.version(), ...metrics }));
    }
  } finally {
    await browser.close();
  }
}
for (const place of process.argv.slice(2)) await measure(place);
