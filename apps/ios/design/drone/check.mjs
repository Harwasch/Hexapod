import assert from "node:assert/strict";
import { chromium } from "../../../web/node_modules/@playwright/test/index.mjs";

const browser = await chromium.launch({ args: ["--disable-gpu"] });
try {
  const page = await browser.newPage({
    viewport: { width: 393, height: 852 },
    deviceScaleFactor: 2,
  });
  await page.goto(new URL("index.html?classic&still", import.meta.url).href);
  const show = (id) => page.evaluate((name) => globalThis.show(name), id);
  for (const id of ["spin", "scanning", "space", "ready", "launch"]) {
    await show(id);
    assert.doesNotMatch(await page.locator("footer").innerText(), /%/, id);
  }
  await show("space");
  await page.getByRole("switch").click();
  assert.equal(await page.locator("#overlay .door").count(), 1);
  for (const id of ["spin", "explore", "space"]) {
    await show(id);
    const holes = await page.evaluate((map) => {
      const canvas = document.querySelector("#world");
      const { width: w, height: h } = canvas;
      const data = canvas.getContext("2d").getImageData(0, 0, w, h).data;
      let empty = 0;
      for (let y = Math.floor(h * 0.39); y < h * 0.54; y++)
        for (let x = Math.floor(w * 0.15); x < w * 0.85; x++)
          if (!data[(y * w + x) * 4 + 3] && (map || !data[((y + 1) * w + x) * 4 + 3])) empty++;
      return empty;
    }, id === "space");
    assert.equal(holes, 0, id);
  }
  const steps = await page.evaluate(() => {
    const pose = globalThis.rehearsal;
    const pair = (stage, t) => pose(stage, t, [0.48, 1.55]);
    return [
      ["ready", "launch"],
      ["launch", "turn"],
      ["turn", "lock"],
      ["lock", "explore"],
    ].map(([a, b]) => {
      const end = pair(a, 1),
        start = pair(b, 0);
      return (
        end.x === start.x &&
        end.y === start.y &&
        end.z === start.z &&
        Math.cos(end.bearing - start.bearing) === 1
      );
    });
  });
  assert.ok(steps.every(Boolean));
  await show("blocked");
  await page.getByRole("button", { name: "Land here" }).click();
  assert.equal(await page.locator("h1").innerText(), "Landing");
  await show("blocked");
  const box = await page.getByLabel("Move box").boundingBox();
  await page.mouse.move(box.x + 32, box.y + 32);
  await page.mouse.down();
  await page.mouse.move(box.x + 110, box.y + 32);
  await page.mouse.up();
  await page.waitForSelector('[data-state="land"]');
  await show("unknown");
  await page.getByRole("button", { name: "Reconnect" }).click();
  assert.equal(await page.locator("h1").innerText(), "Reconnecting");
  assert.equal(await page.locator("aside").isVisible(), false);
  assert.doesNotMatch(await page.locator("footer").innerText(), /%/);
  await show("explore");
  const touch = await page.context().newCDPSession(page);
  const pinch = (type, x) =>
    touch.send("Input.dispatchTouchEvent", {
      type,
      touchPoints: x
        ? [
            { x: 90, y: 330 },
            { x, y: 330 },
          ]
        : [],
    });
  await pinch("touchStart", 170);
  await pinch("touchMove", 250);
  assert.equal(await page.evaluate("zoom"), 2);
  await pinch("touchEnd");
  await page.evaluate("draw(released+6000)");
  assert.ok(await page.evaluate("zoom>1 && zoom<1.01"));
  await page.mouse.move(90, 320);
  await page.mouse.down();
  await page.mouse.move(230, 350);
  assert.ok(await page.evaluate("angle>1 && pitch>0"));
  await page.mouse.up();
  await page.evaluate("draw(released+6000)");
  assert.ok(await page.evaluate("angle<.01 && pitch<.01"));
  await page.getByRole("button", { name: "Stop" }).click();
  assert.equal(await page.locator("h1").innerText(), "Stopping");
} finally {
  await browser.close();
}
