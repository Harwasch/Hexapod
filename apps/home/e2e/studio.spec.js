import { expect, test } from "@playwright/test";
import { gunzipSync } from "node:zlib";
import { readFileSync } from "node:fs";
import { decode } from "../src/mesh.js";

const parts = (path) =>
  decode(Uint8Array.from(gunzipSync(readFileSync("models/" + path + ".mesh"))).buffer).meta.parts;

// Observe successful indexed draws by program and index range. A nonempty canvas
// alone could be the original kit, or even just the rays over the LiDAR.
test.beforeEach(async ({ page }) => {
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
  await page.goto("/");
  await drawn(page, "studio/drone", ["fardrone", "fargimbal", "fardock", "farlid", "farprop"]);
  await drawn(page, "studio/drone", ["fardrone", "fardock", "farlid"], "shadow");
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
  await page.evaluate(() => (window.draws = []));
  await drawn(page, "sensors/gear", ["gauge", "needle"], "kit");
  const count = parts("studio/gauge").gauge[1];
  expect(
    await page.evaluate(
      (count) => window.draws.some(([m, , c]) => m === "studio" && c === count),
      count,
    ),
  ).toBe(false);
});
