import { expect, test } from "@playwright/test";
import { gunzipSync } from "node:zlib";
import { readFileSync } from "node:fs";
import { decode } from "../src/mesh.js";

const parts = (path) =>
  decode(Uint8Array.from(gunzipSync(readFileSync("models/" + path + ".mesh"))).buffer).meta.parts;

// Observe successful indexed draws by program and index range. A nonempty canvas
// alone could be the original kit, or even just the rays over the LiDAR.
test.beforeEach(async ({ page }) => {
  page.faults = [];
  page.on("pageerror", (e) => page.faults.push(e.message));
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.addInitScript(() => {
    const proto = WebGLRenderingContext.prototype;
    const use = proto.useProgram,
      draw = proto.drawElements;
    const programs = new WeakMap();
    let mode;
    window.draws = [];
    proto.useProgram = function (program) {
      use.call(this, program);
      if (!program) return;
      if (!programs.has(program)) {
        programs.set(
          program,
          this.getUniformLocation(program, "studio")
            ? "studio"
            : this.getUniformLocation(program, "red")
              ? "kit"
              : this.getUniformLocation(program, "room")
                ? "shadow"
                : null,
        );
      }
      mode = programs.get(program);
    };
    proto.drawElements = function (...args) {
      draw.apply(this, args);
      if (mode) window.draws.push([mode, args[3] / 2, args[1]]);
    };
  });
});

test.afterEach(({ page }) => expect(page.faults).toEqual([]));

async function drawn(page, path, keys, mode = "studio") {
  const ranges = parts(path);
  for (const key of keys) {
    await expect
      .poll(
        () =>
          page.evaluate(
            ([kind, start, count]) =>
              window.draws.some(([m, s, c]) => m === kind && s === start && c === count),
            [mode, ...ranges[key]],
          ),
        { timeout: 60000, message: key },
      )
      .toBe(true);
  }
}

test("loads studio assemblies at their sections and draws their moving parts", async ({ page }) => {
  const requested = [];
  page.on("request", (r) => requested.push(r.url()));
  await page.addInitScript(() => {
    const proto = CanvasRenderingContext2D.prototype;
    const copy = proto.drawImage;
    proto.drawImage = function (...args) {
      copy.apply(this, args);
      if (this.canvas.id === "c-hero" && document.getElementById("poster").style.opacity === "0") {
        window.firstHero = window.draws.slice();
        proto.drawImage = copy;
      }
    };
  });
  await page.goto("/");
  await drawn(page, "studio/drone", ["fardrone", "fargimbal", "fardock", "farlid", "farprop"]);
  await drawn(page, "studio/drone", ["fardrone", "fardock", "farlid"], "shadow");
  const first = await page.evaluate(() => window.firstHero);
  const drone = parts("studio/drone");
  for (const key of ["fardrone", "fardock", "farlid"])
    expect(first).toContainEqual(["studio", ...drone[key]]);
  const size = await page.locator("#poster").evaluate(async (image) => {
    await image.decode();
    return [image.naturalWidth, image.naturalHeight];
  });
  expect(size).toEqual(page.viewportSize().width <= 860 ? [800, 845] : [1600, 940]);
  expect(requested.some((url) => /(gauge|camera|lidar)-base-/.test(url))).toBe(false);
  for (const [id, path, keys] of [
    ["cam", "camera", ["cam"]],
    ["gauge", "gauge", ["gauge", "needle", "glass"]],
    ["lidar", "lidar", ["lidar", "lidarhead"]],
  ]) {
    const tile = page.locator("#s-" + id);
    await tile.evaluate((e) => e.scrollIntoView({ block: "center", behavior: "instant" }));
    await drawn(page, "studio/" + path, keys);
    await expect
      .poll(
        () =>
          tile.evaluate((c) =>
            c
              .getContext("2d")
              .getImageData(0, 0, c.width, c.height)
              .data.some((v, i) => i % 4 === 3 && v > 200),
          ),
        { timeout: 60000 },
      )
      .toBe(true);
  }
});

test("starts the first scene with the old drone when the new one's download hangs", async ({
  page,
}) => {
  await page.route(/\/drone-base-.*\.webp/, () => undefined);
  await page.goto("/");
  await drawn(page, "drone/gear", ["drone", "dock"], "kit");
  await expect
    .poll(() => page.locator("#poster").evaluate((e) => e.style.opacity), { timeout: 60000 })
    .toBe("0");
});

// Reduced-motion tiles keep their last frame. Verify that it has pixels,
// then request a fresh draw by turning the model with a real pointer.
async function turnFallback(page, tile) {
  const before = await tile.evaluate((c) => {
    const pixels = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
    return pixels.some((v, i) => i % 4 === 3 && v > 200) ? c.toDataURL() : null;
  });
  expect(before).not.toBeNull();
  const { x, y, width, height } = await tile.boundingBox();
  const dx = x > page.viewportSize().width / 2 ? -80 : 80;
  await page.evaluate(() => (window.draws = []));
  await page.mouse.move(x + width / 2, y + height / 2);
  await page.mouse.down();
  await page.mouse.move(x + width / 2 + dx, y + height / 2);
  await page.mouse.up();
  return before;
}

test("an undecodable texture leaves both parts of the old gauge drawing", async ({ page }) => {
  const failed = page.waitForResponse(/gauge-normal-.*\.webp/, { timeout: 60000 });
  await page.route(/gauge-normal-.*\.webp/, (route) =>
    route.fulfill({ contentType: "image/webp", body: "invalid" }),
  );
  const fallback = page.waitForEvent("console", {
    predicate: (m) => m.text().includes("Studio model unavailable gauge"),
    timeout: 60000,
  });
  await page.goto("/");
  await page
    .locator("#s-gauge")
    .evaluate((e) => e.scrollIntoView({ block: "center", behavior: "instant" }));
  await Promise.all([failed, fallback]);
  await drawn(page, "sensors/gear", ["gauge", "needle"], "kit");
  const gauge = page.locator("#s-gauge");
  const before = await turnFallback(page, gauge);
  await drawn(page, "sensors/gear", ["gauge", "needle"], "kit");
  expect(await gauge.evaluate((c) => c.toDataURL())).not.toBe(before);
  const count = parts("studio/gauge").gauge[1];
  expect(
    await page.evaluate(
      (count) => window.draws.some(([m, , c]) => m === "studio" && c === count),
      count,
    ),
  ).toBe(false);
});

const sensors = ".kinds li:not(.node) canvas";
const samples = {
  phone: ["phone", "glass"],
  thermal: ["thermal"],
  air: ["air"],
  motion: ["motion"],
  puck: ["puck", "glass"],
  tag: ["tagcard", "tagdisc"],
  plc: ["plc"],
  power: ["clamp"],
  vib: ["vib"],
  any: ["tricam"],
  robot: ["qbody", "qhip", "qthigh", "qshin"],
  state: ["ubody", "uhead", "uarm", "ufore", "uthigh", "ushin", "ufoot"],
  leak: ["leak", "drop"],
  weather: ["weather", "cups"],
  scale: ["scale", "glass"],
};
// Longest solid dimensions in the 2× desktop references. Ignore translucent
// scan rays, tag pulses and contact shadows when measuring the equipment.
const spans = {
  cam: 128,
  phone: 143,
  any: 130,
  thermal: 139,
  lidar: 111,
  tag: 105,
  plc: 129,
  power: 135,
  vib: 141,
  gauge: 131,
  puck: 118,
  air: 122,
  motion: 113,
  robot: 119,
  state: 138,
  leak: 147,
  weather: 139,
  scale: 145,
};
async function checkFraming(tiles, resting) {
  const bounds = await tiles.evaluateAll(
    (nodes, refs) =>
      nodes
        .filter((c) => c.id.slice(2) in refs)
        .map((c) => {
          const { width: w, height: h } = c;
          const pixels = c.getContext("2d").getImageData(0, 0, w, h).data;
          let left = w,
            right = -1,
            top = h,
            bottom = -1;
          for (let y = 0; y < h; y++)
            for (let x = 0; x < w; x++) {
              if (pixels[4 * (y * w + x) + 3] < 250) continue;
              left = Math.min(left, x);
              right = Math.max(right, x);
              top = Math.min(top, y);
              bottom = Math.max(bottom, y);
            }
          return {
            name: c.id.slice(2),
            w,
            h,
            margin: Math.min(left, top, w - 1 - right, h - 1 - bottom),
            span: Math.max(right - left, bottom - top) + 1,
          };
        }),
    spans,
  );
  expect(bounds).toHaveLength(Object.keys(spans).length);
  for (const { name, w, h, margin, span } of bounds) {
    expect(span, name).toBeGreaterThan(0);
    expect(margin, name).toBeGreaterThan(0);
    // A slow machine makes the page draw at 1x. A 39 px tile then loses whole
    // edge pixels to antialiasing (4 units each here), so its size says nothing.
    if (resting && w === h && w >= 80)
      expect(Math.abs((162 * span) / w - spans[name]), name).toBeLessThanOrEqual(
        0.05 * spans[name],
      );
  }
}
async function section(page) {
  await page.goto("/");
  await page
    .locator("#net")
    .evaluate((el) => el.scrollIntoView({ block: "center", behavior: "instant" }));
}
async function frames(page, n) {
  await page.evaluate(async (n) => {
    for (let i = 0; i < n; i++) await new Promise(requestAnimationFrame);
  }, n);
}

test("upgrades visible tiles, leaves reduced-motion copies still, and turns all 18", async ({
  page,
}) => {
  const requests = [];
  page.on("request", (r) => requests.push(r.url()));
  await page.addInitScript(() => {
    const p = CanvasRenderingContext2D.prototype,
      copy = p.drawImage;
    window.copies = {};
    p.drawImage = function (...args) {
      const id = this.canvas.id;
      if (id.startsWith("s-") && id !== "s-twin") window.copies[id] = (window.copies[id] || 0) + 1;
      return copy.apply(this, args);
    };
  });
  await page.goto("/");
  // Leave one tile inside the preload margin, entirely outside the viewport.
  await page
    .addStyleTag({ content: "#s-air{position:fixed!important;top:calc(100vh + 5px)!important}" })
    .then((style) => style.evaluate((s) => (s.id = "outside")));
  await page
    .locator("#net")
    .evaluate((el) => el.scrollIntoView({ block: "center", behavior: "instant" }));
  for (const [name, keys] of Object.entries(samples))
    if (name !== "air") await drawn(page, "studio/" + name, keys);
  expect(requests.some((url) => url.includes("/air-base-"))).toBe(false);
  expect(await page.evaluate(() => window.copies["s-air"] || 0)).toBe(0);
  await page.evaluate(() => document.getElementById("outside").remove());
  await drawn(page, "studio/air", ["air"]);
  for (const [path, key] of [
    ["camera", "cam"],
    ["lidar", "lidarhead"],
    ["gauge", "needle"],
  ])
    await drawn(page, "studio/" + path, [key]);
  for (const map of ["normal", "orm"])
    expect(requests.filter((url) => url.includes("/instruments-" + map + "-"))).toHaveLength(1);
  await frames(page, 3);
  const counts = await page.evaluate(() => window.copies);
  expect(Object.keys(counts)).toHaveLength(18);
  await frames(page, 5);
  expect(await page.evaluate(() => window.copies)).toEqual(counts);
  const tiles = page.locator(sensors);
  await checkFraming(tiles, true);
  const initial = await tiles.evaluateAll((nodes) =>
    nodes.map((c) => {
      const before = c.toDataURL();
      for (const [type, x] of [
        ["pointerdown", 100],
        ["pointermove", 195],
        ["pointerup", 195],
      ])
        c.dispatchEvent(new PointerEvent(type, { pointerId: 1, clientX: x, clientY: 40 }));
      return before;
    }),
  );
  await frames(page, 4);
  expect(
    await tiles.evaluateAll(
      (nodes, before) => nodes.filter((c, i) => c.toDataURL() === before[i]).map((c) => c.id),
      initial,
    ),
  ).toEqual([]);
  await checkFraming(tiles, false);
  await page.locator("#s-puck").evaluate((c) => {
    c.style.width = "103px";
  });
  await expect
    .poll(() => page.locator("#s-puck").evaluate((c) => c.width), { timeout: 60000 })
    .toBe(103);
});

test("a vertical swipe starting on a sensor scrolls the page", async ({ page }) => {
  const session = await page.context().newCDPSession(page);
  await session.send("Emulation.setTouchEmulationEnabled", { enabled: true });
  await section(page);
  await drawn(page, "studio/puck", ["puck"]);
  const { x, y, width, height } = await page.locator("#s-puck").boundingBox();
  const top = await page.evaluate(() => scrollY);
  for (let i = 0; i < 7; i++) {
    await session.send("Input.dispatchTouchEvent", {
      type: i ? "touchMove" : "touchStart",
      touchPoints: [{ x: x + width / 2, y: y + height / 2 - 20 * i }],
    });
  }
  await session.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await expect.poll(() => page.evaluate(() => scrollY), { timeout: 60000 }).toBeGreaterThan(top);
});

for (const fault of ["derivatives", "shader", "texture size", "context loss"]) {
  test("keeps complete original sensor assemblies on " + fault, async ({ page }) => {
    await page.addInitScript((fault) => {
      const p = WebGLRenderingContext.prototype;
      const extension = p.getExtension,
        parameter = p.getParameter,
        source = p.shaderSource;
      p.getExtension = function (key) {
        window.graphics = this;
        if (fault === "derivatives" && key === "OES_standard_derivatives") return null;
        return extension.call(this, key);
      };
      p.getParameter = function (key) {
        if (fault === "texture size" && key === this.MAX_TEXTURE_SIZE) return 512;
        return parameter.call(this, key);
      };
      p.shaderSource = function (shader, text) {
        if (fault === "shader" && text.includes("normalMap,orm,studio")) text = "invalid";
        source.call(this, shader, text);
      };
    }, fault);
    await section(page);
    if (fault === "context loss") {
      await drawn(page, "studio/puck", ["puck", "glass"]);
      await page.evaluate(() => {
        window.graphics.getExtension("WEBGL_lose_context").loseContext();
        window.draws = [];
      });
    }
    await drawn(
      page,
      "sensors/gear",
      [
        "gauge",
        "needle",
        "lidar",
        "lidarhead",
        "air",
        "motion",
        "thermal",
        "tagcard",
        "tagdisc",
        "clamp",
        "plc",
        "vib",
        "leak",
        "drop",
        "weather",
        "cups",
        "scale",
      ],
      "kit",
    );
    await drawn(page, "bots", ["puck", ...samples.robot, ...samples.state], "kit");
    await drawn(page, "drone/gear", ["phone", "tricam"], "kit");
    await frames(page, 3);
    expect(await page.evaluate(() => window.draws.some(([mode]) => mode === "studio"))).toBe(false);
    expect(
      await page.locator(sensors).evaluateAll((nodes) =>
        nodes
          .filter(
            (c) =>
              !c
                .getContext("2d")
                .getImageData(0, 0, c.width, c.height)
                .data.some((a, i) => i % 4 === 3 && a > 200),
          )
          .map((c) => c.id),
      ),
    ).toEqual([]);
  });
}

test("a missing phone mesh stays turnable while other upgrades and animations continue", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.route(/\/phone-.*\.mesh$/, (r) => r.abort());
  const failed = page.waitForEvent("console", {
    predicate: (m) => m.text().includes("Studio model unavailable phone"),
    timeout: 60000,
  });
  await section(page);
  await failed;
  await drawn(page, "studio/air", ["air"]);
  await drawn(page, "studio/gauge", ["needle"]);
  await Promise.all(
    ["tag", "vib", "robot", "state", "weather", "leak"].map(async (id) => {
      await drawn(page, "studio/" + id, samples[id]);
      const tile = page.locator("#s-" + id);
      const image = () => tile.evaluate((c) => c.toDataURL());
      const first = await image();
      await expect.poll(image, { timeout: 60000, message: id }).not.toBe(first);
    }),
  );
  const tile = page.locator("#s-phone");
  const before = await turnFallback(page, tile);
  await drawn(page, "drone/gear", ["phone"], "kit");
  await drawn(page, "studio/gauge", ["needle"]);
  expect(await tile.evaluate((c) => c.toDataURL())).not.toBe(before);
  const still = [parts("studio/air").air, parts("studio/phone").phone];
  expect(
    await page.evaluate(
      (ranges) =>
        window.draws.some(
          ([mode, start, count]) =>
            mode === "studio" && ranges.some(([s, c]) => s === start && c === count),
        ),
      still,
    ),
  ).toBe(false);
});
