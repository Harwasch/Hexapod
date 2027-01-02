// How one place on the live site loads, read only: nothing but GET reaches the API.
//   KEY=... PLACE=LR4 OUT=private-folder node e2e/live-loading.mjs
// Never prints the key, an address or an id. OUT gets pictures of a private place: keep them
// on this machine. SITE, API, MBIT (20), BUILD (the build the blocks must come from) are optional.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium, devices } = require("@playwright/test");
const { KEY, PLACE, OUT, BUILD, MBIT = "20", CHROME } = process.env;
const SITE = process.env.SITE ?? "https://twin-web-f57.pages.dev";
const API = process.env.API ?? "https://twin-api.fly.dev/api/v1";
if (!KEY || !PLACE || !OUT) throw Error("needs KEY, PLACE and OUT");
mkdirSync(OUT, { recursive: true, mode: 0o700 });

const get = async (path) => {
  const answer = await fetch(API + path, { headers: { Authorization: "Bearer " + KEY } });
  if (!answer.ok) throw Error(`reading the place: ${String(answer.status)}`);
  return answer.json();
};
const named = (await get("/scenes")).filter((s) => s.name?.trim().startsWith(PLACE));
if (named.length !== 1) throw Error(`${String(named.length)} places have that name`);
const id = named[0].id;
const real = (await get(`/scenes/${id}/snapshot`)).elements.filter((e) => e.layer === "real");
const files = real.filter((e) => e.class === "mesh-blocks");
console.info(
  "levels",
  real.filter((e) => e.class === "mesh-lod").length,
  "block files",
  files.length,
);
if (!files.length) throw Error("the place has no blocks");
if (BUILD)
  console.info(
    "from the build",
    files.some((e) => e.evidenceRefs.includes(BUILD)),
  );
const blockPaths = new Set(files.map((e) => e.url.split("/previews/")[1]));
const isBlocks = (url) => blockPaths.has(new URL(url).pathname.split("/previews/")[1]);

const browser = await chromium.launch({
  ...(CHROME ? { executablePath: CHROME } : {}),
  args: process.env.GPU === "1" ? ["--ignore-gpu-blocklist", "--enable-gpu", "--use-angle=gl"] : [],
});
const sizes = {
  computer: { viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 },
  phone: { ...devices["iPhone 15"], defaultBrowserType: undefined, deviceScaleFactor: 2 },
};
/** `blocks`: as it is. `whole`: no parts to be had, so the plain model. `lost`: some parts fail. */
async function run(size, mode) {
  const context = await browser.newContext(sizes[size]);
  await context.addInitScript((writeToken) => {
    localStorage.setItem("twin.settings.v1", JSON.stringify({ state: { writeToken }, version: 3 }));
  }, KEY);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.name));
  let reads = 0;
  let spoiled = 0;
  await context.route("**/api/v1/**", (route) => {
    const request = route.request();
    if (!["GET", "HEAD", "OPTIONS"].includes(request.method())) return route.abort();
    if (isBlocks(request.url())) {
      reads++;
      // The first read is the index. Losing it is another matter than losing a block.
      if (mode === "lost" && reads > 2 && reads % 4 === 0) return (spoiled++, route.abort());
      if (mode === "whole")
        return route.fulfill({ body: "all", headers: { "access-control-allow-origin": "*" } });
    }
    return route.continue();
  });
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  const speed = (Number(MBIT) * 1e6) / 8;
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: 30,
    downloadThroughput: speed,
    uploadThroughput: speed,
  });
  const models = new Set();
  let bytes = 0;
  cdp.on("Network.requestWillBeSent", (e) => {
    if (/\/previews\/\d+/.test(e.request.url)) models.add(e.requestId);
  });
  cdp.on("Network.loadingFinished", (e) => {
    if (models.has(e.requestId)) bytes += e.encodedDataLength;
  });
  const mb = () => +(bytes / 2 ** 20).toFixed(1);
  const start = Date.now();
  await page.goto(`${SITE}/scene.html#${id}`);
  await page.addStyleTag({ content: ".stage, .stage canvas { background: #f0f !important }" });
  const canvas = page.locator(".stage canvas").first();
  const wait = (check, timeout = 120_000) =>
    page.waitForFunction(
      ([source]) => {
        const c = document.querySelector(".stage canvas");
        return c ? new Function("d", "return " + source)(c.dataset) : false;
      },
      [check],
      { timeout, polling: 50 },
    );
  const seen = {};
  await wait("!!d.realLod");
  seen.firstPictureS = (Date.now() - start) / 1000;
  const settled = async () => {
    if (mode === "whole") await wait("Number(d.realLod) >= 1", 180_000);
    else {
      await wait("(d.blocks ?? '').includes(':')");
      await page.waitForTimeout(400);
      await wait("d.blocksBusy === '0'", 180_000);
    }
    await page.waitForTimeout(700);
  };
  await settled();
  seen.sharpS = (Date.now() - start) / 1000;
  seen.sharpMb = mb();
  const shot = async (name) => {
    const path = `${OUT}/${size}-${mode}-${name}.png`;
    await page.screenshot({ path });
    return readFileSync(path).toString("base64");
  };
  const shots = [await shot("far")];
  await canvas.focus();
  await page.evaluate(() => {
    window.gaps = [];
    let last = performance.now();
    const tick = (now) => {
      window.gaps.push(now - last);
      last = now;
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  const key = async (name, times) => {
    for (let i = 0; i < times; i++) await page.keyboard.press(name);
  };
  await key("+", 12);
  const at = Date.now();
  await settled();
  seen.sharpAfterZoomS = (Date.now() - at) / 1000;
  shots.push(await shot("near"));
  await key("Shift+ArrowLeft", 12);
  await settled();
  shots.push(await shot("turned"));
  const gaps = await page.evaluate(() => window.gaps);
  gaps.sort((a, b) => b - a);
  seen.worstFrameMs = Math.round(gaps[0]);
  seen.slowFrames = `${String(gaps.filter((g) => g > 100).length)} of ${String(gaps.length)} over 100 ms`;
  seen.totalMb = mb();
  seen.level = await canvas.getAttribute("data-real-lod");
  seen.blocksShown =
    (await canvas.getAttribute("data-blocks"))?.split(" ").filter(Boolean).length ?? 0;
  seen.blocksMemoryMb = await canvas.getAttribute("data-blocks-mb");
  seen.canvases = await page.locator(".stage canvas").count();
  if (mode === "lost") seen.readsLost = spoiled;
  seen.pageErrors = errors.length;
  console.info(size, mode, JSON.stringify(seen));
  await page.close();
  await context.close();
  return { seen, shots };
}
/** Of two pictures from the same place: holes (the background shows) only in the first, and
 * pixels of clearly another colour. In percent of the model. */
async function compare(a, b) {
  const page = await browser.newPage();
  const result = await page.evaluate(
    async ([one, two]) => {
      const pixels = async (png) => {
        const bitmap = await createImageBitmap(
          await (await fetch("data:image/png;base64," + png)).blob(),
        );
        const ctx = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d");
        ctx.drawImage(bitmap, 0, 0);
        return ctx.getImageData(0, 0, bitmap.width, bitmap.height).data;
      };
      const [p, q] = [await pixels(one), await pixels(two)];
      const back = (d, i) => d[i] > 220 && d[i + 1] < 60 && d[i + 2] > 220;
      let model = 0;
      let holes = 0;
      let other = 0;
      for (let i = 0; i < p.length; i += 4) {
        if (back(q, i)) continue;
        model++;
        if (back(p, i)) holes++;
        else if (Math.max(...[0, 1, 2].map((k) => Math.abs(p[i + k] - q[i + k]))) > 60) other++;
      }
      const share = (n) => +((100 * n) / Math.max(1, model)).toFixed(3);
      return { holes: share(holes), otherColour: share(other) };
    },
    [a, b],
  );
  await page.close();
  return result;
}
const report = { mbit: Number(MBIT) };
for (const size of Object.keys(sizes)) {
  const made = {};
  for (const mode of ["blocks", "whole", "lost"]) {
    made[mode] = await run(size, mode).catch((error) => {
      console.info(size, mode, "FAILED", String(error.message).split("\n")[0].slice(0, 160));
      return null;
    });
    (report[size] ??= {})[mode] = made[mode]?.seen ?? "failed";
  }
  for (const mode of ["blocks", "lost"])
    if (made[mode] && made.whole)
      for (const [i, name] of ["far", "near", "turned"].entries()) {
        const found = await compare(made[mode].shots[i], made.whole.shots[i]);
        (report[size][mode].against ??= {})[name] = found;
        console.info(size, mode, "against the whole model,", name, JSON.stringify(found));
      }
}
writeFileSync(`${OUT}/report.json`, JSON.stringify(report, null, 1));
await browser.close();
