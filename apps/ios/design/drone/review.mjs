// From the repo root, node apps/ios/design/drone/review.mjs <output directory>
import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "../../../web/node_modules/@playwright/test/index.mjs";
const out = process.argv[2];
const browser = await chromium.launch({ args: ["--disable-gpu", "--renderer-process-limit=2"] });
const url = new URL("index.html?classic", import.meta.url).href;
const errors = [];
try {
  for (const [width, height] of [
    [393, 852],
    [320, 568],
    [440, 956],
  ]) {
    const dir = out + "/" + width;
    await mkdir(dir, { recursive: true });
    const p = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 2 });
    p.on("pageerror", (e) => errors.push(e.message));
    await p.goto(url + "&still");
    await p.evaluate(() => document.fonts.ready);
    for (const id of await p.evaluate("Object.keys(screens).filter(k=>!guide.stages[k])")) {
      await p.evaluate('show("' + id + '")');
      await p.screenshot({ path: dir + "/" + id + ".png" });
      if (id === "space") {
        await p.getByRole("switch").click();
        await p.waitForTimeout(250);
        await p.screenshot({ path: dir + "/doorways.png" });
      }
    }
    await p.goto(url + "&still&large&reduce#explore");
    await p.screenshot({ path: dir + "/accessible.png" });
    await p.close();
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
