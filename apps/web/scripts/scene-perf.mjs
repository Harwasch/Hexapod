#!/usr/bin/env node
// Measures what the /scene app costs a visitor, against a production build, so a change can be
// judged by the same numbers before and after it.
//
//   pnpm --filter @twin/web build
//   node apps/web/scripts/scene-perf.mjs                 # reads apps/web/dist, 3 runs
//   node apps/web/scripts/scene-perf.mjs --runs 5 --json out.json --port 5321
//   node apps/web/scripts/scene-perf.mjs --cpu 4          # a phone-speed CPU
//
// It needs the read-only Office dump (e2e/officeFixture.ts; OFFICE_DUMP overrides the path) and
// Playwright's Chromium. It serves the build with `vite preview` and answers the API from the dump
// at the network layer, as the e2e specs do, on software WebGL (SwiftShader), as they do too, so
// frame rates are a CPU-bound proxy, comparable only between runs on the same machine.
//
// What it reports:
// - bundle: gzip bytes scene.html loads before its first frame, and what opening a place adds.
// - list: navigation start to the first place card on screen (Places list ready to use).
// - open: from a click on the Office card (hovered 300 ms first), to its first mesh chunk drawn, first splats drawn, and
//   Spark's sort settled; plus every API request the open made, so duplicate fetches show.
// - orbit: frame rate, frame times and main-thread script time per frame over a 10 s mouse
//   orbit, and React commits during it.
// - idle: React commits and frames drawn during 10 s with the camera still (a poll that
//   re-renders, or a loop that never rests, shows here).
// - heap: JS heap in use after the place settled and after the orbit.
// - back: from a click on Back to the places list on screen again.

import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";
import { measure, pageGraph } from "./check-bundle.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const web = resolve(here, "..");
const args = process.argv.slice(2);
const option = (name, fallback) => {
  const i = args.indexOf("--" + name);
  return i >= 0 ? args[i + 1] : fallback;
};
const dist = resolve(option("dist", join(web, "dist")));
const port = Number(option("port", process.env.E2E_PORT ?? "5321"));
const runs = Number(option("runs", "3"));
const jsonOut = option("json");
/** `--profile name`: CPU profiles of each run's open and orbit (name.open.cpuprofile, …). */
const profileOut = option("profile");
const ORBIT_MS = 10_000;
const IDLE_MS = 10_000;
/**
 * The link the bundle arrives over (`--net none` for loopback): 40 ms each way and 30 Mbit/s,
 * a good phone or home connection. The API is answered in-page, so only the build's own files
 * (scripts, styles, Spark's WebAssembly) feel it; that is where code splitting shows.
 */
/** `--cpu 4`: slow the page's CPU fourfold, about a mid-range phone (1 = this machine). */
const CPU = Number(option("cpu", "1"));
/** Time the in-page API takes to answer each request (`--api-ms`), as a nearby server does. */
const API_MS = Number(option("api-ms", "120"));
const NET =
  option("net", "home") === "none"
    ? null
    : { offline: false, latency: 80, downloadThroughput: 3_750_000, uploadThroughput: 1_250_000 };

const { hasOffice, office } = await import(join(web, "e2e/officeFixture.ts"));
if (!hasOffice()) {
  console.error("scene-perf: needs the Office dump (OFFICE_DUMP)");
  process.exit(2);
}

function bundle() {
  const up = pageGraph(dist, "scene.html");
  const all = pageGraph(dist, "scene.html", { dynamic: true });
  // What a place adds: every on-demand chunk reachable from the place view.
  const open = new Map([...all.files].filter(([path]) => !up.files.has(path)));
  const first = measure(up.files);
  const more = measure(open);
  return {
    firstLoadGzipKB: Math.round((first.js.gzip + first.css.gzip) / 100) / 10,
    firstLoadFiles: first.js.count + first.css.count,
    onDemandGzipKB: Math.round((more.js.gzip + more.css.gzip) / 100) / 10,
  };
}

async function preview() {
  const child = spawn(
    "pnpm",
    ["exec", "vite", "preview", "--port", String(port), "--strictPort", "--outDir", dist],
    { cwd: web, stdio: ["ignore", "pipe", "pipe"] },
  );
  const url = `http://127.0.0.1:${port}`;
  for (let i = 0; i < 100; i++) {
    try {
      if ((await fetch(url + "/scene.html")).ok) return { child, url };
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  child.kill();
  throw Error("vite preview did not start on " + url);
}

const SOFTWARE_GL = [
  "--use-gl=angle",
  "--use-angle=swiftshader",
  "--enable-unsafe-swiftshader",
  "--ignore-gpu-blocklist",
];

/** Counts React commits through the DevTools hook, which production React also calls. */
function hook() {
  const counts = { commits: 0 };
  window.__scenePerf = counts;
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true,
    renderers: new Map(),
    inject(renderer) {
      this.renderers.set(this.renderers.size + 1, renderer);
      return this.renderers.size;
    },
    onCommitFiberRoot() {
      counts.commits++;
    },
    onCommitFiberUnmount: () => undefined,
    onPostCommitFiberRoot: () => undefined,
    checkDCE: () => undefined,
  };
}

async function route(page, data) {
  const { scene, elements, previews } = data;
  const other = { ...scene, id: "00000000-0000-4000-8000-000000000002", name: "Reading corner" };
  const requests = [];
  await page.route("**/api/v1/**", async (r) => {
    if (API_MS) await new Promise((done) => setTimeout(done, API_MS));
    const url = new URL(r.request().url());
    const path = url.pathname.replace(/^\/api\/v1/, "");
    requests.push(r.request().method() + " " + path + url.search);
    const version = /\/previews\/(\d+)$/.exec(path)?.[1];
    if (version) {
      const body = previews.get(Number(version));
      return body
        ? r.fulfill({ body, contentType: "application/octet-stream" })
        : r.fulfill({ status: 404, json: {} });
    }
    if (path === "/scenes" && url.searchParams.get("deleted")) return r.fulfill({ json: [] });
    if (path === "/scenes") return r.fulfill({ json: [scene, other] });
    if (path === "/scenes/active") return r.fulfill({ json: [] });
    if (path === "/sites" || path.startsWith("/captures")) return r.fulfill({ json: [] });
    if (path.endsWith("/lod")) return r.fulfill({ status: 404, json: {} });
    // No room server: the viewer keeps retrying to join, as it does offline.
    if (path.endsWith("/token")) return r.fulfill({ status: 503, json: {} });
    if (path.endsWith("/snapshot"))
      return r.fulfill({ json: { scene, sensors: [], elements, events: [] } });
    if (path.endsWith("/sensors")) return r.fulfill({ json: [] });
    if (path.endsWith("/agent/status") || path.endsWith("/agent/enabled"))
      return r.fulfill({ json: {} });
    if (path.endsWith("/live/wake")) return r.fulfill({ json: {} });
    if (path.includes("/thumbnail/")) return r.fulfill({ status: 404, json: {} });
    return r.fulfill({ json: scene });
  });
  return requests;
}

async function metric(cdp, name) {
  const { metrics } = await cdp.send("Performance.getMetrics");
  return metrics.find((m) => m.name === name)?.value ?? 0;
}
async function heap(cdp) {
  return Math.round((await metric(cdp, "JSHeapUsedSize")) / 1e5) / 10;
}

const quantile = (list, q) => {
  const sorted = [...list].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? NaN;
};

async function once(browser, url, data) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await context.addInitScript(() => {
    localStorage.setItem(
      "twin.settings.v1",
      JSON.stringify({ state: { writeToken: "perf-token" }, version: 3 }),
    );
  });
  await context.addInitScript(hook);
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");
  if (CPU > 1) await cdp.send("Emulation.setCPUThrottlingRate", { rate: CPU });
  if (NET) {
    await cdp.send("Network.enable");
    await cdp.send("Network.emulateNetworkConditions", NET);
  }
  const requests = await route(page, data);
  const out = {};

  await page.goto(url + "/scene.html");
  const card = page.locator(".scene-cards a").first();
  await card.waitFor({ timeout: 30_000 });
  // Disk cache on: a second visit is what a returning person feels; this is the first.
  out.listReadyMs = Math.round(await page.evaluate(() => performance.now()));

  // What the list waited on: the document, the last of its code, fonts, and the list itself.
  out.listWaterfallMs = await page.evaluate(() => {
    const ends = (test) =>
      Math.round(
        Math.max(
          0,
          ...performance
            .getEntriesByType("resource")
            .filter((e) => test(e.name))
            .map((e) => e.responseEnd),
        ),
      );
    return {
      document: Math.round(performance.getEntriesByType("navigation")[0].responseEnd),
      code: ends((n) => /\.(js|css)$/.test(n)),
      fonts: ends((n) => /\.(woff2?|ttf)$/.test(n)),
      list: ends((n) => /\/api\/v1\/scenes$/.test(n)),
    };
  });
  // Give the list a moment, as a person would, before choosing a place.
  await page.waitForTimeout(1500);
  // A person points at a card for a moment before clicking it.
  const before = requests.length;
  await card.hover();
  await page.waitForTimeout(300);
  if (profileOut) {
    await cdp.send("Profiler.enable");
    await cdp.send("Profiler.setSamplingInterval", { interval: 200 });
    await cdp.send("Profiler.start");
  }
  const clicked = await page.evaluate(() => performance.now());
  await card.click();
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  const since = async () => Math.round((await page.evaluate(() => performance.now())) - clicked);
  const chunks = data.elements.filter((e) => e.layer === "mesh").length;
  await page.waitForFunction(() => Number(document.querySelector(".stage")?.dataset.mesh) > 0, {
    timeout: 60_000,
    polling: 16,
  });
  out.firstMeshMs = await since();
  await page.waitForFunction(
    (n) => Number(document.querySelector(".stage")?.dataset.mesh) >= n,
    chunks,
    { timeout: 60_000, polling: 16 },
  );
  out.allMeshMs = await since();
  await page.waitForFunction(
    () => Number(document.querySelector(".stage canvas")?.dataset.splats) > 0,
    { timeout: 60_000, polling: 16 },
  );
  out.firstSplatsMs = await since();
  await page.waitForFunction(
    () => document.querySelector(".stage canvas")?.dataset.splatSettled === "true",
    { timeout: 90_000, polling: 50 },
  );
  out.settledMs = await since();
  if (profileOut) {
    const { profile } = await cdp.send("Profiler.stop");
    writeFileSync(profileOut + ".open.cpuprofile", JSON.stringify(profile));
  }
  // When the place view's code and Spark arrived, after the click (start of fetch → end).
  const chunks2 = await page.evaluate(
    (t0) =>
      Object.fromEntries(
        performance
          .getEntriesByType("resource")
          .filter((e) => /\/(RoomView|three\.module|spark\.module)-[^/]*\.js$/.test(e.name))
          // Each name can have a small facade chunk too: keep the biggest, the code itself.
          .sort((a, b) => a.decodedBodySize - b.decodedBodySize)
          .map((e) => [
            e.name.replace(/.*\/([A-Za-z.]+)-[^/]*$/, "$1"),
            [Math.round(e.startTime - t0), Math.round(e.responseEnd - t0)],
          ]),
      ),
    clicked,
  );
  out.codeArrivedMs = chunks2;
  const opened = requests.slice(before).map((r) => r.replace(/\/previews\/\d+.*/, "/previews/*"));
  const tally = {};
  for (const r of opened) tally[r] = (tally[r] ?? 0) + 1;
  out.openRequests = tally;
  // The same preview (version and size) asked for twice is a wasted download.
  const previewReads = requests.slice(before).filter((r) => r.includes("/previews/"));
  out.duplicatePreviews = previewReads.length - new Set(previewReads).size;
  out.heapSettledMB = await heap(cdp);

  // Idle: camera still, polls running. The stage rewrites data-mesh on every frame it draws,
  // so its attribute writes count the frames drawn with nothing moving.
  const idle0 = await page.evaluate(() => {
    const perf = window.__scenePerf;
    perf.draws = 0;
    perf.observer = new MutationObserver((records) => {
      perf.draws += records.length;
    });
    perf.observer.observe(document.querySelector(".stage"), { attributeFilter: ["data-mesh"] });
    return perf.commits;
  });
  await page.waitForTimeout(IDLE_MS);
  const idle = await page.evaluate(() => {
    const perf = window.__scenePerf;
    perf.observer.disconnect();
    return { commits: perf.commits, draws: perf.draws };
  });
  out.idleCommits = idle.commits - idle0;
  out.idleDraws = idle.draws;

  // Orbit: a steady drag across the canvas for ORBIT_MS, counting frames.
  const box = await canvas.boundingBox();
  if (!box) throw Error("no canvas");
  const cx = box.x + box.width / 2,
    cy = box.y + box.height / 2;
  await page.evaluate(() => {
    const perf = window.__scenePerf;
    perf.frames = [];
    perf.commits0 = perf.commits;
    let last = performance.now();
    perf.running = true;
    // Event Timing: how long the page took to handle the press that starts the orbit.
    perf.input = {};
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        const took = e.processingEnd - e.processingStart;
        perf.input[e.name] = Math.max(perf.input[e.name] ?? 0, took);
      }
    }).observe({ type: "event", durationThreshold: 16, buffered: false });
    const step = (t) => {
      perf.frames.push(t - last);
      last = t;
      if (perf.running) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
  if (profileOut) await cdp.send("Profiler.start");
  const script0 = await metric(cdp, "ScriptDuration");
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  const start = Date.now();
  let i = 0;
  while (Date.now() - start < ORBIT_MS) {
    const phase = (2 * Math.PI * (Date.now() - start)) / 5000;
    await page.mouse.move(cx + 200 * Math.sin(phase), cy + 40 * Math.sin(2 * phase));
    i++;
  }
  await page.mouse.up();
  const script = (await metric(cdp, "ScriptDuration")) - script0;
  if (profileOut) {
    const { profile } = await cdp.send("Profiler.stop");
    writeFileSync(profileOut + ".orbit.cpuprofile", JSON.stringify(profile));
  }
  const orbit = await page.evaluate(() => {
    const perf = window.__scenePerf;
    perf.running = false;
    return {
      frames: perf.frames.slice(1),
      commits: perf.commits - perf.commits0,
      input: perf.input,
    };
  });
  const total = orbit.frames.reduce((a, b) => a + b, 0);
  out.orbitFps = Math.round((orbit.frames.length / total) * 1000 * 10) / 10;
  out.orbitFrameP50Ms = Math.round(quantile(orbit.frames, 0.5));
  out.orbitFrameP95Ms = Math.round(quantile(orbit.frames, 0.95));
  out.orbitLongFrames = orbit.frames.filter((f) => f > 100).length;
  out.orbitCommits = orbit.commits;
  // Slowest handling of the press and of a drag step (ms; 0 when all were under 16 ms).
  out.pressHandlerMs = Math.round(orbit.input.pointerdown ?? 0);
  out.dragHandlerMs = Math.round(orbit.input.pointermove ?? 0);
  // Main-thread JavaScript per drawn frame, the part of a frame this code controls.
  out.orbitScriptMsPerFrame = Math.round((script * 1000 * 100) / orbit.frames.length) / 100;
  out.orbitMoves = i;
  out.heapAfterOrbitMB = await heap(cdp);

  // Back to Places: how long until the list is on screen again.
  // Timed from here, not in the page: a Back that reloads restarts the page's clock.
  const back = Date.now();
  await page.locator("header").getByRole("link", { name: "Places" }).click();
  await page.locator(".scene-cards a").first().waitFor({ timeout: 30_000 });
  out.backToListMs = Date.now() - back;
  await context.close();
  return out;
}

const median = (list) => quantile(list, 0.5);

const report = { bundle: bundle(), runs: [] };
const data = office();
const server = await preview();
const browser = await chromium.launch({ args: SOFTWARE_GL });
try {
  for (let r = 0; r < runs; r++) {
    const result = await once(browser, server.url, data);
    report.runs.push(result);
    console.error(`run ${String(r + 1)}: ${JSON.stringify(result)}`);
  }
} finally {
  await browser.close();
  server.child.kill();
}
const keys = Object.keys(report.runs[0]).filter((k) => typeof report.runs[0][k] === "number");
report.median = Object.fromEntries(keys.map((k) => [k, median(report.runs.map((r) => r[k]))]));
report.median.openRequests = report.runs[0].openRequests;
console.info(JSON.stringify({ bundle: report.bundle, median: report.median }, null, 2));
if (jsonOut) writeFileSync(jsonOut, JSON.stringify(report, null, 2));
