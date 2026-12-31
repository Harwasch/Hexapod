import assert from "node:assert/strict";
import { rename } from "node:fs/promises";
import { chromium } from "../../../web/node_modules/@playwright/test/index.mjs";
const out = process.argv[2];
const browser = await chromium.launch({ args: ["--disable-gpu", "--renderer-process-limit=2"] });
const size = { width: 393, height: 852 };
const page = await browser.newPage({ viewport: size, recordVideo: { dir: out, size } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
const wait = async (id) =>
  page.waitForFunction((name) => globalThis.currentScreen() === name, id, { timeout: 16000 });
const click = async (name) => page.getByRole("button", { name, exact: true }).click();
async function slide(x, y, to) {
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(to, y, { steps: 10 });
  await page.mouse.up();
}
async function launch() {
  await wait("confirm");
  await page.mouse.move(186, 775);
  await page.mouse.down();
  await wait("joining");
  await page.mouse.up();
  await wait("place");
  await click("Place drone at centre");
  await wait("ready");
  await slide(54, 770, 155);
  await wait("ready");
  await slide(54, 770, 347);
  await wait("launch");
  await wait("explore");
}
try {
  await page.goto(new URL("index.html?classic", import.meta.url).href);
  await page.evaluate("globalThis.currentScreen=()=>state");
  await page.waitForTimeout(900);
  await click("Start scan");
  await wait("space");
  const edge = await page.getByLabel("Right edge").boundingBox();
  await slide(edge.x + 22, edge.y + 22, edge.x - 12);
  assert.ok(await page.evaluate("edges[1]<0"));
  await page.getByRole("switch").click();
  await page.waitForTimeout(1200);
  await click("Continue");
  await launch();
  await wait("swap");
  await page.waitForTimeout(900);
  await click("Swap battery");
  await page.waitForTimeout(800);
  await click("Continue");
  await launch();
  await wait("home");
  await wait("swap");
  await page.waitForTimeout(900);
  await click("Copy files");
  await wait("done");
  await page.waitForTimeout(4500);
  await click("Done");
  await wait("spin");
  assert.deepEqual(errors, []);
} finally {
  const video = page.video();
  await page.close();
  await rename(await video.path(), out + "/flow.webm");
  await browser.close();
}
