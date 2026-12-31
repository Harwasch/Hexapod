// Real scene.html, with both API and Vite restricted to loopback.
import { chromium } from "../../../apps/web/node_modules/@playwright/test/index.mjs";
import { createServer } from "../../../apps/web/node_modules/vite/dist/node/index.js";
import { readFile, writeFile, mkdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const root = resolve(process.argv[2]);
const web = fileURLToPath(new URL("../../../apps/web", import.meta.url));
const shots = join(root, "web");
const read = async (name) => JSON.parse(await readFile(join(root, name), "utf8"));
const config = await read("place.json");
const port = Number(process.env.E2E_PORT);
const api = Number(process.env.DRONE_API_PORT);
if (!port || !api) throw Error("Local ports required");
await mkdir(shots);
process.chdir(web);
process.env.VITE_NEON_AUTH_URL = "";
const server = await createServer({
  root: web,
  configLoader: "runner",
  cacheDir: join(process.env.TMPDIR, "sortie-vite-" + port),
  server: {
    host: "127.0.0.1",
    port,
    strictPort: true,
    hmr: false,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:" + api,
        changeOrigin: true,
        headers: { Authorization: "Bearer " + process.env.API_WRITE_TOKEN },
      },
    },
  },
  logLevel: "error",
});
await server.listen();
const browser = await chromium.launch({
  args: ["--renderer-process-limit=2", "--disable-dev-shm-usage"],
});
try {
  const page = await browser.newPage({ viewport: { width: 1364, height: 618 } });
  await page.route(/^https?:\/\/(?!127\.0\.0\.1[:/])/, (r) => r.abort());
  page.on("pageerror", (e) => console.error(e.message));
  page.on("response", (r) => {
    if (r.url().includes("/mission/")) console.log("Board", r.status());
    if (r.status() >= 400 && r.status() !== 404) console.error(r.status(), r.url().split("?")[0]);
  });
  const scene = "http://127.0.0.1:" + port + "/scene.html#" + config.path.split("/").pop();
  await page.goto(scene);

  const stage = page.locator(".stage");
  await stage.waitFor({ timeout: 20000 });
  // In a loopback-only namespace Linux has no default route. Chromium
  // may infer offline even though this page and the API share a socket host.
  await page.context().setOffline(false);
  if (!(await page.evaluate(() => navigator.onLine))) {
    const session = await page.context().newCDPSession(page);
    await session.send("Network.enable");
    const link = {
      connectionType: "ethernet",
      offline: false,
      latency: 0,
      uploadThroughput: -1,
      downloadThroughput: -1,
    };
    await session.send("Network.emulateNetworkConditions", link);
    await session.send("Network.overrideNetworkState", link);
  }
  console.log("Online", await page.evaluate(() => navigator.onLine));
  await page.waitForFunction(
    () => Number(document.querySelector(".stage")?.dataset.keyframes) > 0,
    null,
    { timeout: 16000 },
  );
  let n = 0,
    answered = false;
  const times = {};
  async function shot(name) {
    times[name] = Number(process.hrtime.bigint()) / 1e9;
    await page.screenshot({ path: join(shots, name + ".jpg"), quality: 94 });
    await writeFile(join(shots, "times.json"), JSON.stringify(times));
    console.log(name, await stage.getAttribute("data-keyframes"), Date.now());
  }
  async function inspect() {
    if (config.site === "home") {
      await page.getByRole("button", { name: "Cutaway", exact: true }).click();
      await page.mouse.move(10, 10);
    }
    await delay(900);
  }
  await inspect();
  await shot("spin");
  await writeFile(join(shots, "ready"), "");
  for (let i = 0; i < 450; i++) {
    if (existsSync(join(root, "finished.json"))) break;
    const question = page.locator(".mission-question");
    if (!answered && existsSync(join(root, "1")) && !(await question.isVisible())) {
      await delay(100);
      continue;
    }
    if (!answered && existsSync(join(root, "1/board.json")) && (await question.isVisible())) {
      await shot("question");
      await question
        .getByRole("button", { name: "Scan it too", exact: true })
        .click({ timeout: 3500 });
      await page.locator(".mission-receipt").waitFor({ timeout: 3000 });
      answered = true;
      await shot("web-answer");
    }
    if (await page.locator(".flight-panel .preview img").isVisible()) {
      await shot("live-" + String(n++).padStart(3, "0"));
    }
    await delay(900);
  }
  await page.reload();
  await stage.waitFor();
  await page.waitForFunction(
    () => Number(document.querySelector(".stage")?.dataset.keyframes) > 0,
    null,
    { timeout: 15000 },
  );
  await inspect();
  await shot("finished");
  await writeFile(join(shots, "result.json"), JSON.stringify({ answered, shots: n }));
} finally {
  await browser.close();
  await server.close();
}
