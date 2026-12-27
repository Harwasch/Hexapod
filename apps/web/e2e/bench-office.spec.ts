import { expect, test } from "@playwright/test";
import { appendFileSync } from "node:fs";
import { hasOffice, serveOffice } from "./officeFixture";

// A measurement, not a check: tools/bench/overnight.sh runs it against `vite preview` of the
// production build and reads the JSON line each run appends to BENCH_OUT. Skipped in the
// normal suite.
const out = process.env.BENCH_OUT;
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, trace: "off" });

test("bench: Office place load, orbit fps and heap", async ({ page }) => {
  test.skip(!out, "Set BENCH_OUT (tools/bench/overnight.sh)");
  test.skip(!hasOffice(), "Needs the Office prod copy");
  test.setTimeout(180000);
  await page.addInitScript(() => {
    // A production build asks for a token first; the API is mocked, so any token passes.
    localStorage.setItem(
      "twin.settings.v1",
      JSON.stringify({ state: { writeToken: "bench" }, version: 3 }),
    );
    const marks: Record<string, number> = {};
    const tasks: [number, number][] = [];
    (window as unknown as { bench: unknown }).bench = { marks, tasks };
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) tasks.push([e.startTime, e.startTime + e.duration]);
    }).observe({ type: "longtask", buffered: true });
    const seen = () => {
      const stage = document.querySelector<HTMLElement>(".stage");
      const canvas = stage?.querySelector("canvas");
      const now = performance.now();
      const mark = (k: string, ok: boolean) => {
        if (ok && marks[k] === undefined) marks[k] = now;
      };
      mark("canvas", !!canvas);
      mark("mesh", Number(stage?.dataset.mesh ?? 0) > 0);
      mark("photo", !!canvas?.dataset.photoAt);
      // Real is the photo-textured mesh: first textured cell, first full-resolution photo.
      mark("textured", Number(canvas?.dataset.realTextured ?? 0) > 0);
      mark("sharp", Number(canvas?.dataset.realFull ?? 0) > 0);
    };
    new MutationObserver(seen).observe(document, {
      subtree: true,
      childList: true,
      attributes: true,
    });
  });
  const { scene, elements } = await serveOffice(page);
  const chunks = elements.filter((e) => e.layer === "mesh").length;
  await page.goto("/scene.html#" + scene.id);
  const real = page.getByRole("button", { name: "Scan", exact: true });
  await expect(real).toBeVisible({ timeout: 60000 });
  const interactive = await page.evaluate(() => performance.now());
  const stage = page.locator(".stage");
  const canvas = stage.locator("canvas");
  await expect(stage).toHaveAttribute("data-mesh", String(chunks), { timeout: 60000 });
  const meshAll = await page.evaluate(() => performance.now());
  await expect(canvas).toHaveAttribute("data-real-textured", /^[1-9]/, { timeout: 60000 });
  await expect(canvas).toHaveAttribute("data-real-full", /^[1-9]/, { timeout: 90000 });
  // Quiet window for the time-to-interactive rule: 5 s with no long task.
  await page.waitForTimeout(5000);
  const load = await page.evaluate(() => {
    const b = (window as unknown as { bench: { marks: Record<string, number> } }).bench;
    const tasks = (window as unknown as { bench: { tasks: [number, number][] } }).bench.tasks;
    const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming;
    const fcp = performance.getEntriesByName("first-contentful-paint")[0]?.startTime ?? null;
    // TTI (Lighthouse-style): end of the last long task before a 5 s quiet window, not
    // earlier than DOMContentLoaded.
    let tti = nav.domContentLoadedEventEnd;
    const sorted = tasks.toSorted((a, z) => a[0] - z[0]);
    for (let i = 0; i < sorted.length; i++) {
      const [, end] = sorted[i]!;
      const next = sorted[i + 1]?.[0] ?? Infinity;
      tti = Math.max(tti, end);
      if (next - end >= 5000) break;
    }
    return {
      marks: b.marks,
      fcp,
      dcl: nav.domContentLoadedEventEnd,
      tti,
      longTasks: tasks.length,
      longTaskMs: tasks.reduce((s, [a, z]) => s + z - a, 0),
    };
  });
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("HeapProfiler.collectGarbage");
  const heap = (await cdp.send("Runtime.getHeapUsage")) as { usedSize: number; totalSize: number };
  // 10 s orbit: drag across the stage while counting animation frames in the page.
  const box = (await canvas.boundingBox())!;
  const cx = box.x + box.width / 2,
    cy = box.y + box.height / 2;
  await page.evaluate(() => {
    const w = window as unknown as { frames_: number[]; stopFrames: boolean };
    w.frames_ = [];
    w.stopFrames = false;
    const tick = (t: number) => {
      w.frames_.push(t);
      if (!w.stopFrames) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  const start = Date.now();
  let i = 0;
  while (Date.now() - start < 10000) {
    const a = (i++ / 60) * Math.PI * 2;
    await page.mouse.move(cx + Math.cos(a) * 200, cy + Math.sin(a) * 60);
    await page.waitForTimeout(16);
  }
  await page.mouse.up();
  const orbit = await page.evaluate(() => {
    const w = window as unknown as { frames_: number[]; stopFrames: boolean };
    w.stopFrames = true;
    const f = w.frames_;
    const gaps = f
      .slice(1)
      .map((t, k) => t - f[k]!)
      .sort((a, z) => a - z);
    return {
      frames: f.length,
      seconds: (f.at(-1)! - f[0]!) / 1000,
      p95FrameMs: gaps[Math.ceil(gaps.length * 0.95) - 1] ?? null,
    };
  });
  const result = {
    scene: scene.id,
    meshChunks: chunks,
    elements: elements.length,
    interactiveMs: interactive,
    meshAllMs: meshAll,
    ...load,
    heapUsedMB: heap.usedSize / 2 ** 20,
    heapTotalMB: heap.totalSize / 2 ** 20,
    orbitFps: orbit.frames / orbit.seconds,
    orbitP95FrameMs: orbit.p95FrameMs,
    orbitFrames: orbit.frames,
    // Adaptive resolution and the GPU budget (stage.ts): the ratio the orbit ended at.
    pixelRatio: Number(await stage.getAttribute("data-pixel-ratio")) || 1,
    gpuMb: Number(await stage.getAttribute("data-gpu-mb")) || null,
    gpuCapMb: Number(await stage.getAttribute("data-gpu-cap-mb")) || null,
  };
  console.info("BENCH", JSON.stringify(result));
  appendFileSync(out!, JSON.stringify(result) + "\n");
});
