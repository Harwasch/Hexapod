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
  page.waitForFunction((name) => globalThis.currentScreen() === name, id, { timeout: 26000 });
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
  await wait("ready");
  await page.waitForTimeout(700);
  await slide(54, 770, 347);
  await wait("launch");
  await wait("explore");
}
async function review(action) {
  await page.waitForTimeout(1500);
  await click("3D");
  await page.waitForTimeout(1500);
  await click("Check wires");
  await page.waitForTimeout(1400);
  await click("Wires checked");
  await page.waitForTimeout(900);
  await click("Confirm");
  await wait("confirmed");
  await page.waitForTimeout(900);
  await click(action);
  await launch();
}
try {
  await page.goto(new URL("index.html?property", import.meta.url).href);
  await page.evaluate("globalThis.currentScreen=()=>state");
  await page.waitForTimeout(1600);
  await click("Speak mission");
  await wait("outline");
  await review("Pair drone");
  await page.waitForSelector("article");
  await page.waitForTimeout(3100);
  await page.evaluate('guide.spoken("yes")');
  assert.equal(await page.evaluate("guide.answer"), "yes");
  await wait("landed");
  assert.match(await page.locator(".missing").innerText(), /East barn/);
  await page.waitForTimeout(1900);
  await click("Next battery");
  await wait("remaining");
  await review("Continue");
  await wait("home");
  await wait("landed");
  await page.waitForTimeout(900);
  await click("Copy files");
  await wait("done");
  await page.waitForTimeout(3200);
  await click("Done");
  await wait("mission");
  assert.deepEqual(errors, []);
} finally {
  const video = page.video();
  await page.close();
  await rename(await video.path(), out + "/property.webm");
  await browser.close();
}
