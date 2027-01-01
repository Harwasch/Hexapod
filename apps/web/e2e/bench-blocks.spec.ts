import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { closeSync, openSync, readSync, readFileSync, writeFileSync } from "node:fs";

// Bench, not a gate: a real block file (tools/pipeline/block_pack.py) in the place view.
//   BLOCKS=room.blocks COARSE=b.glb FINE=room.glb OUT=dir pnpm exec playwright test bench-blocks
// Without FINE the coarse model stands in for the plain one. MBIT limits the line.
// BACK=#f0f draws the background in that colour, so that cracks between blocks stand out.
// COARSE must be a plain level (JPEG or PNG pictures), not a block with KTX2 ones.
const { BLOCKS, COARSE, FINE, OUT = "." } = process.env;
const MBIT = Number(process.env.MBIT ?? 20);
const phone = process.env.PHONE === "1";
test.skip(!BLOCKS || !COARSE, "needs BLOCKS and COARSE");
test.use({
  viewport: phone ? { width: 393, height: 760 } : { width: 1280, height: 800 },
  deviceScaleFactor: phone ? 2 : 1,
  hasTouch: phone,
  isMobile: phone,
  trace: "off",
  ...(phone
    ? {
        userAgent:
          "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/143.0.0.0 Mobile/15E148 Safari/604.1",
      }
    : {}),
});

for (const mode of ["blocks", "whole"] as const)
  test(mode, async ({ page }) => {
    test.setTimeout(240_000);
    const scene = { id: randomUUID(), version: 9, name: "Room", createdAt: "2026-12-31T19:49:33Z" };
    const sensor = randomUUID();
    const base = {
      layer: "real",
      createdAt: scene.createdAt,
      pose: [-3, 0, -2, 0, 0, 0, 1],
      bounds: [-3, 0, -2, 3, 2.6, 2],
      provenance: "inferred",
      evidenceRefs: [sensor, "a", "b"],
    };
    const elements = [
      { ...base, id: `real:${sensor}:lod0`, version: 7, class: "mesh-lod", lod: 0 },
      { ...base, id: `real:${sensor}:lod1`, version: 8, class: "mesh-lod", lod: 1 },
      ...(mode === "blocks"
        ? [{ ...base, id: `real:${sensor}:blocks`, version: 9, class: "mesh-blocks" }]
        : []),
    ].map((e) => ({ ...e, url: `/api/v1/scenes/${scene.id}/previews/${String(e.version)}` }));
    const fd = openSync(BLOCKS!, "r");
    let bytes = 0;
    let line = Promise.resolve();
    // One line of MBIT shared by every request.
    const send = (n: number) => {
      bytes += n;
      line = line.then(() => new Promise((done) => setTimeout(done, (n * 8) / (MBIT * 1000))));
      return line;
    };
    await page.addInitScript((writeToken) => {
      localStorage.setItem(
        "twin.settings.v1",
        JSON.stringify({ state: { writeToken }, version: 3 }),
      );
    }, randomUUID());
    await page.route("**/api/v1/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/scenes")) return route.fulfill({ json: [scene] });
      if (path.endsWith("/active") || path.endsWith("/sensors")) return route.fulfill({ json: [] });
      if (path.endsWith("/snapshot"))
        return route.fulfill({ json: { scene, sensors: [], elements, events: [], scans: [] } });
      if (path.endsWith("/lod"))
        return route.fulfill({ json: { version: 0, mesh: [], photoMax: 160 } });
      const version = Number(/\/previews\/(\d+)$/.exec(path)?.[1]);
      if (!version) return route.fulfill({ json: path.endsWith(scene.id) ? scene : [] });
      let body: Buffer;
      if (version < 9) body = readFileSync(version === 7 ? COARSE! : (FINE ?? COARSE!));
      else {
        const [, from, to] = /bytes=(\d+)-(\d+)/.exec(route.request().headers().range ?? "")!;
        body = Buffer.alloc(Number(to) - Number(from) + 1);
        body = body.subarray(0, readSync(fd, body, 0, body.length, Number(from)));
      }
      await send(body.length);
      return route.fulfill({ status: version < 9 ? 200 : 206, body }).catch(() => undefined);
    });
    await page.goto("/scene.html#" + scene.id);
    await page.reload();
    if (process.env.BACK)
      await page.addStyleTag({
        content: `.stage, .stage canvas { background: ${process.env.BACK} !important }`,
      });
    const start = Date.now();
    const canvas = page.locator(".stage canvas");
    const seen: Record<string, number | string | null> = {};
    await expect(canvas).toHaveAttribute("data-real-lod", /./, { timeout: 60_000 });
    seen.coarseMs = Date.now() - start;
    const settled = async () => {
      if (mode === "blocks") {
        await expect(canvas).toHaveAttribute("data-blocks", /:/, { timeout: 60_000 });
        await page.waitForTimeout(300);
        await expect(canvas).toHaveAttribute("data-blocks-busy", "0", { timeout: 90_000 });
      } else await expect(canvas).toHaveAttribute("data-real-lod", "1", { timeout: 90_000 });
      await page.waitForTimeout(700);
    };
    await settled();
    seen.settledMs = Date.now() - start;
    seen.settledMb = +(bytes / 2 ** 20).toFixed(1);
    const shot = (name: string) => page.screenshot({ path: `${OUT}/${mode}-${name}.png` });
    await shot("far");
    await canvas.focus();
    // Worst frame while moving in and round.
    await page.evaluate(() => {
      const w = window as unknown as { gaps: number[] };
      w.gaps = [];
      let last = performance.now();
      const tick = (now: number) => {
        w.gaps.push(now - last);
        last = now;
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
    for (let i = 0; i < 16; i++) await page.keyboard.press("+");
    const at = Date.now();
    if (mode === "blocks") {
      const target = phone ? 2 : 1;
      await expect
        .poll(
          async () => {
            const error = Number(await canvas.getAttribute("data-blocks-error"));
            return error <= Math.max(target, Number(await canvas.getAttribute("data-blocks-held")));
          },
          { intervals: [50], timeout: 60_000 },
        )
        .toBe(true);
      seen.inSightMs = Date.now() - at;
    }
    await shot("moving");
    await settled();
    seen.nearMs = Date.now() - at;
    await shot("near");
    for (let i = 0; i < 12; i++) await page.keyboard.press("Shift+ArrowLeft");
    await settled();
    await shot("turned");
    seen.totalMb = +(bytes / 2 ** 20).toFixed(1);
    seen.gpuMb = await page.locator(".stage").getAttribute("data-gpu-mb");
    seen.blocksMb = await canvas.getAttribute("data-blocks-mb");
    seen.shown = (await canvas.getAttribute("data-blocks"))?.split(" ").length ?? 0;
    seen.worstFrameMs = await page.evaluate(() =>
      Math.round(Math.max(...(window as unknown as { gaps: number[] }).gaps)),
    );
    closeSync(fd);
    writeFileSync(`${OUT}/${mode}.json`, JSON.stringify(seen, null, 1));
    console.info(mode, JSON.stringify(seen));
  });
