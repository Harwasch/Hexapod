import type { Sample } from "../src/scene/sample";
import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { tmpdir } from "node:os";
import { randomUUID } from "node:crypto";
import { pick as pickView, setLayer } from "./sceneViews";

const live = resolve(import.meta.dirname, "../../../tools/live");
const measure = process.env.SCENE_BENCH === "1";
const photos = process.env.SCENE_SHOTS === "1";
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: photos ? 2 : 1,
  trace: "off",
});
interface Counters {
  name: string;
  video: number;
  data: number;
  depth: number;
}
declare global {
  interface Window {
    sceneBench: {
      stats: () => Promise<Counters[]>;
      samples: Sample[];
    };
  }
}
const reading = (page: Page) =>
  page.evaluate(async () => ({ tracks: await window.sceneBench.stats(), time: Date.now() }));
async function benchmark(page: Page) {
  const results = [];
  if (process.env.SCENE_PROFILE) {
    const stage = page.locator(".stage");
    // Profile the live stream alone, without the fallback photo or a model.
    await setLayer(page, "Photo", false);
    await expect(stage).toHaveAttribute("data-photo-visible", "false");
  }
  for (const level of ["Idle", "Watch", "Live", "Scan"]) {
    for (const tile of await page.locator("article").all()) {
      await tile.locator(".camera-open").click();
      if (!(await tile.locator(".levels").isVisible()))
        await tile.getByRole("button", { name: "Sensor details" }).click();
      await tile.getByRole("button", { name: level, exact: true }).click();
      await expect(tile).toHaveAttribute("data-level", level);
      await page.keyboard.press("Escape");
    }
    await expect
      .poll(() =>
        page.evaluate(() =>
          Array.from(document.querySelectorAll("video")).every(
            (v) => v.readyState >= 2 && v.currentTime > 0,
          ),
        ),
      )
      .toBe(true);
    if (process.env.SCENE_PROFILE && level === "Scan") {
      await page.evaluate(() => document.querySelectorAll("video").forEach((v) => v.pause()));
    }
    // Exclude the codec switch, then collect a fixed stats window.
    await page.waitForTimeout(2500);
    const before = await reading(page);
    const readings = [before];
    for (let i = 1; i <= 10; i++) {
      await page.waitForTimeout(Math.max(0, before.time + i * 1000 - Date.now()));
      readings.push(await reading(page));
    }
    const after = readings[10]!;
    const samples = await page.evaluate(
      ({ start, end }) => window.sceneBench.samples.filter((s) => s.ms >= start && s.drawn <= end),
      { start: before.time, end: after.time },
    );
    results.push({ level, before, after, readings, samples });
  }
  execFileSync(process.execPath, [resolve(live, "bench/report.mjs")], {
    input: JSON.stringify(results),
  });
}
test("scene room draws the scanning phone and the RTSP camera", async ({ page }) => {
  test.setTimeout(measure ? 200000 : 100000);
  const env = { ...process.env, LIVE_STATE: resolve(tmpdir(), "room-" + randomUUID()) };
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  const cesium: string[] = [];
  page.on("request", (r) => {
    if (/cesium/i.test(r.url())) cesium.push(r.url());
  });
  try {
    const { api, scene } = JSON.parse(
      execFileSync(resolve(live, "scripts/dev-up.sh"), ["--sim", "--synthetic"], {
        env,
        encoding: "utf8",
      }),
    ) as { api: string; scene: string };
    await page.route("**/api/v1/scenes/**", async (route) => {
      const url = new URL(route.request().url());
      const response = await route.fetch({ url: api + url.pathname.slice("/api/v1".length) });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html#" + scene);
    await expect(page.getByRole("heading", { name: "Living room" })).toBeVisible();
    const stage = page.locator(".stage");
    await expect(stage).toHaveAttribute("data-cameras", "2", { timeout: 30000 });
    const count = (key: string) => stage.getAttribute("data-" + key).then(Number);
    for (const key of ["trail", "mesh"]) {
      const initial = await count(key);
      await expect.poll(() => count(key)).toBeGreaterThan(Math.max(2, initial));
    }
    await expect(page.getByText("Simulated")).toHaveCount(2);
    await expect
      .poll(
        async () =>
          page.evaluate(
            () =>
              Array.from(document.querySelectorAll("video")).filter(
                (v) => v.videoWidth > 0 && v.currentTime > 0,
              ).length,
          ),
        { timeout: 25000 },
      )
      .toBe(2);
    await expect
      .poll(async () => (await reading(page)).tracks.find((t) => t.name === "iPhone")?.depth)
      .toBeGreaterThan(0);
    if (photos) {
      await expect.poll(() => count("mesh")).toBeGreaterThan(65);
      await expect.poll(() => count("trail")).toBeGreaterThan(100);
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/scan.jpg"),
        quality: 68,
      });
      await page.mouse.move(490, 455);
      await page.mouse.down();
      await page.mouse.move(563, 495, { steps: 5 });
      await page.mouse.up();
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/orbit.jpg"),
        quality: 68,
      });
    }
    const pick = (name: string) => pickView(page, name);
    await pick("Trail");
    await pick("Live");
    await pick("Model");
    await expect(stage).toHaveAttribute("data-photo-visible", "true");
    for (const key of ["cameras", "live", "mesh"])
      await expect(stage).toHaveAttribute("data-" + key + "-visible", "false");
    await expect(stage).toHaveAttribute("data-agent-model-visible", "true");
    await pick("Shape");
    await expect(stage).toHaveAttribute("data-mesh-visible", "true");
    await pick("Real");
    await expect(stage).toHaveAttribute("data-photo-visible", "true");
    await pick("Trail");
    await pick("Live");
    const phone = page.locator('[data-sensor="iPhone"]');
    await phone.locator(".camera-open").click();
    await phone.getByRole("button", { name: "Sensor details" }).click();
    await phone.getByText("Watch", { exact: true }).click();
    await expect(phone).toHaveAttribute("data-level", "Watch");
    await phone.getByRole("button", { name: "Auto" }).click();
    await expect(phone).toHaveAttribute("data-level", "Scan");
    await page.keyboard.press("Escape");
    if (measure) await benchmark(page);
    expect(errors).toEqual([]);
    expect(cesium).toEqual([]);
  } finally {
    await page.close();
    execFileSync(resolve(live, "scripts/dev-down.sh"), [], { env });
  }
});
