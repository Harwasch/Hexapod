import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { preview } from "./screen-preview.mjs";
const test = createRequire(
  import.meta.resolve("../../../web/node_modules/@playwright/test/index.mjs"),
);
const { PNG } = createRequire(test.resolve("playwright"))("playwright-core/lib/utilsBundle");
const sizes = [
  [393, 852],
  [375, 667],
  [430, 932],
  [320, 568],
];
const states = [
  "explore",
  "question",
  "refused",
  "paused",
  "home",
  "clear",
  "lost",
  "camera",
  "wait",
  "stop",
  "land",
];

function inspect() {
  const problems = [];
  const all = (selector) => Array.from(document.querySelectorAll(selector));
  const box = (e) => e.getBoundingClientRect().toJSON();
  const meets = (a, b) =>
    a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
  const outside = (a, b) =>
    a.left < b.left - 1 || a.top < b.top - 1 || a.right > b.right + 1 || a.bottom > b.bottom + 1;
  const screen = { left: 0, top: 0, right: innerWidth, bottom: innerHeight };
  const canvas = document.querySelector("canvas");
  const buttons = all("button");
  const stop = box(document.querySelector('[data-action="stop"]'));
  for (const b of buttons) {
    const r = box(b),
      name = b.dataset.action;
    if (outside(r, screen) || r.width < 44 || r.height < 44) problems.push("target " + name);
    if (
      name !== "stop" &&
      (stop.top - r.bottom < 24 || r.width * r.height >= stop.width * stop.height)
    )
      problems.push("Stop clearance or size " + name);
    for (const other of buttons)
      if (b !== other && meets(r, box(other)))
        problems.push(name + " meets " + other.dataset.action);
    for (const svg of b.querySelectorAll("svg"))
      if (outside(box(svg), r)) problems.push("icon " + name);
  }
  const text = [];
  const walker = document.createTreeWalker(document.querySelector("main"), NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const n = walker.currentNode;
    if (!n.data.trim()) continue;
    const range = document.createRange();
    range.selectNodeContents(n);
    for (const r of range.getClientRects()) {
      if (
        outside(r, screen) ||
        outside(r, box(n.parentElement.closest("button,header,article,svg")))
      )
        problems.push("cut " + n.data);
      for (const [other, rect] of text)
        if (meets(rect, r)) problems.push(other + " overlaps " + n.data);
      for (const b of buttons)
        if (!b.contains(n) && meets(r, box(b))) problems.push("under button " + n.data);
      text.push([n.data, r]);
    }
  }
  const floats = all("article, button, .telemetry, h1, .estimate, .notice");
  const marks = all(".next,.airframe,.area,.ghost");
  for (const e of marks) {
    const r = box(e);
    if (
      outside(r, screen) ||
      floats.some((b) => meets(r, box(b))) ||
      marks.some((m) => m !== e && meets(r, box(m)))
    )
      problems.push("obscured " + e.getAttribute("class"));
  }
  if (
    !document.body.innerText.includes("Simulated") ||
    !document.fonts.check("600 16px Instrument")
  )
    problems.push("label/font");
  if (all(".pick,.spot,[data-action=closer]").length || /Scan closer/.test(document.body.innerText))
    problems.push("closer");
  if (all('[data-flight="lost"]').length) {
    if (
      !all(".ghost circle[stroke-dasharray]").length ||
      all(".path > :not(.ghost),.height,.estimate").length ||
      /\d+ (?:m|min|sec)\b/.test(document.body.innerText)
    )
      problems.push("lost");
  }
  return {
    problems,
    stop,
    canvas: box(canvas),
    camera: canvas.dataset.camera,
    // Include only the changing controls and their painted shadow bounds.
    masks: all("article,nav button,.notice,.estimate,.area").map((el) => [
      box(el),
      el.matches("article,button") ? 16 : 10,
    ]),
  };
}

// Compare raw 2x frames before palette reduction. No colour tolerance.
function compare(a, b) {
  const { width, height } = a.png;
  const before = new Uint32Array(a.png.data.buffer, a.png.data.byteOffset, width * height);
  const after = new Uint32Array(b.png.data.buffer, b.png.data.byteOffset, width * height);
  const mask = new Uint8Array(width * height);
  for (const [r, pad] of [...a.masks, ...b.masks]) {
    const left = Math.max(0, Math.floor((r.left - pad) * 2)),
      right = Math.min(width, Math.ceil((r.right + pad) * 2));
    for (
      let y = Math.max(0, Math.floor((r.top - pad) * 2));
      y < Math.min(height, (r.bottom + pad) * 2);
      y++
    )
      mask.fill(1, y * width + left, y * width + right);
  }
  let checked = 0;
  for (let i = 0; i < before.length; i++)
    if (!mask[i]) {
      if (before[i] !== after[i])
        throw Error("pixel changed at " + [i % width, Math.floor(i / width)]);
      checked++;
    }
  assert.ok(checked > width * height * 0.55);
  return checked;
}
await preview(async (page, open) => {
  let count = 0,
    pixels = 0;
  const problems = [];
  const action = (name) => page.locator('[data-action="' + name + '"]');
  for (const size of sizes) {
    let anchor;
    for (const big of [false, true]) {
      let base;
      for (const id of states) {
        const label = [size, big, id].join(" ");
        await open("a2", size, id, big);
        const r = await page.evaluate(inspect);
        const fixed = { stop: r.stop, canvas: r.canvas, camera: r.camera };
        anchor ??= fixed;
        assert.deepEqual(fixed, anchor, label);
        assert.deepEqual(
          [r.canvas.x, r.canvas.y, r.canvas.width, r.canvas.height],
          [0, 0, ...size],
        );
        assert.ok(r.camera);
        assert.equal(
          await page.locator("main").getAttribute("data-flight"),
          ["question", "camera", "refused"].includes(id) ? "explore" : id,
        );
        if (id === "home") assert.ok(await action("pause").isEnabled());
        if (id === "question") {
          assert.equal(await page.locator(".area").count(), 1);
          assert.equal(await page.locator(".answers button").count(), 3);
        }
        if (["explore", "question", "refused"].includes(id)) {
          assert.equal(await page.locator(".next,.airframe").count(), 2);
          r.png = PNG.sync.read(await page.screenshot());
          if (!base) base = r;
          else
            try {
              pixels += compare(base, r);
            } catch (e) {
              problems.push(label + " " + e.message);
            }
        }
        if (r.problems.length) problems.push(label + " " + r.problems.join(", "));
        count++;
      }
    }
    console.log(size, count, "layouts so far", problems.length, "issues", problems.slice(-3));
  }
  assert.deepEqual(problems, []);
  console.log(pixels, "identical exposed pixels");
  await open("a2", sizes[3], "explore", true);
  const anchor = await action("stop").boundingBox();
  for (const name of ["camera", "room", "follow"]) {
    await action(name).click();
    assert.equal(await action(name).getAttribute("aria-pressed"), "true");
    assert.deepEqual(await action("stop").boundingBox(), anchor);
  }
  await open("a2", sizes[3], "question", true);
  await action("yes").click();
  assert.equal(await page.locator(".notice").innerText(), "Window added");
  for (const [request, expected] of [
    ["pause", "paused"],
    ["resume", "explore"],
    ["home", "home"],
    ["pause", "paused"],
    ["resume", "home"],
  ]) {
    await action(request).click();
    assert.match(await page.locator(".notice").innerText(), /requested/);
    assert.deepEqual((await page.evaluate(inspect)).problems, []);
    assert.deepEqual(await action("stop").boundingBox(), anchor);
    await page.waitForSelector('[data-flight="' + expected + '"]');
  }
  await open("a2", sizes[3], "home", true, false, "&refuse");
  await action("pause").click();
  await page.getByText("Can't reach", { exact: true }).waitFor();
  assert.equal(await page.locator("main").getAttribute("data-flight"), "home");
  await action("pause").click();
  await action("stop").dispatchEvent("pointerdown");
  assert.equal(await page.locator("h1").innerText(), "Stopping");
  await open("a2", sizes[0], "clear");
  await action("land").click();
  assert.equal(await page.locator("h1").innerText(), "Landing");
  console.log("Views, answer, requests, pause on return, refusal, Stop and landing passed");
});
