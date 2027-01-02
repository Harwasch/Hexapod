import { expect, test, type Page, type Route } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { glb } from "../src/scene/layers/glbFixture";
import { pack, type Part } from "../src/scene/blocks/fixture";

// A finished model in detail blocks: coarse at once, sharper where the camera is near, within
// one memory limit, and never a hole on the way.
test.use({ viewport: { width: 700, height: 520 }, deviceScaleFactor: 1, trace: "off" });

const SIZE = 8;
/** A piece of floor with its picture over all of it. */
function floor(x: number, z: number, size: number, jpeg: Buffer) {
  const at = [x, 0, z, x + size, 0, z, x, 0, z + size, x + size, 0, z + size];
  return new Uint8Array(glb(at, [0, 2, 1, 1, 2, 3], { uvs: [0, 0, 1, 0, 0, 1, 1, 1], jpeg }));
}
/** Every level halves the size and the error. `side` is what each picture is counted as. */
function tree(pictures: Buffer[], side: number, level = 0, x = 0, z = 0): Part {
  const size = SIZE / 2 ** level;
  const last = level === pictures.length - 1;
  const corners = last ? [] : [0, 1, 2, 3];
  return {
    box: [x, 0, z, x + size, 0.01, z + size],
    error: last ? 0 : 0.05 / 2 ** level,
    glb: floor(x, z, size, pictures[level]!),
    pictures: [[side, side, "jpeg"]],
    gpuBytes: side * side * 4 * (4 / 3) + 200,
    children: corners.length
      ? corners.map((i) =>
          tree(pictures, side, level + 1, x + (i % 2) * (size / 2), z + (i >> 1) * (size / 2)),
        )
      : undefined,
  };
}

// Red at first, then greener with each level: what shows says which level it is.
const COLOURS = ["#c02020", "#a06020", "#60a020", "#20c020"];
async function open(
  page: Page,
  side: number,
  parts: (route: Route) => Promise<void> | void,
  coarse: Promise<void> = Promise.resolve(),
) {
  const jpegs: Buffer[] = [];
  for (const colour of COLOURS)
    jpegs.push(
      Buffer.from(
        await page.evaluate(async (fill) => {
          const canvas = new OffscreenCanvas(256, 256);
          const ctx = canvas.getContext("2d")!;
          ctx.fillStyle = fill;
          ctx.fillRect(0, 0, 256, 256);
          const blob = await canvas.convertToBlob({ type: "image/jpeg", quality: 0.9 });
          return btoa(String.fromCharCode(...new Uint8Array(await blob.arrayBuffer())));
        }, colour),
        "base64",
      ),
    );
  const scene = {
    id: randomUUID(),
    version: 9,
    name: "Game room",
    createdAt: "2026-12-31T19:49:33Z",
  };
  const sensor = randomUUID();
  const refs = [sensor, randomUUID(), randomUUID()];
  const element = {
    layer: "real",
    createdAt: scene.createdAt,
    pose: [-SIZE / 2, 0, -SIZE / 2, 0, 0, 0, 1],
    bounds: [-SIZE / 2, 0, -SIZE / 2, SIZE / 2, 0.01, SIZE / 2],
    provenance: "inferred",
    evidenceRefs: refs,
  };
  const elements = [
    { ...element, id: `real:${sensor}:lod0`, version: 7, class: "mesh-lod", lod: 0 },
    { ...element, id: `real:${sensor}:lod1`, version: 8, class: "mesh-lod", lod: 1 },
    { ...element, id: `real:${sensor}:blocks`, version: 9, class: "mesh-blocks" },
  ].map((e) => ({ ...e, url: `/api/v1/scenes/${scene.id}/previews/${String(e.version)}` }));
  const file = Buffer.from(pack(tree(jpegs, side)));
  const reads = { fine: 0, ranges: 0, bytes: 0 };
  await page.addInitScript((writeToken) => {
    localStorage.setItem("twin.settings.v1", JSON.stringify({ state: { writeToken }, version: 3 }));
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
    if (version === 7) {
      await coarse;
      const body = Buffer.from(floor(0, 0, SIZE, jpegs[0]!));
      return route.fulfill({ body }).catch(() => undefined);
    }
    if (version === 8) {
      reads.fine++;
      return route.fulfill({ body: Buffer.from(floor(0, 0, SIZE, jpegs[3]!)) });
    }
    if (version === 9) {
      await parts(route);
      const asked = /^bytes=(\d+)-(\d+)$/.exec(route.request().headers().range ?? "");
      if (!asked) return route.abort();
      const body = file.subarray(Number(asked[1]), Number(asked[2]) + 1);
      reads.ranges++;
      reads.bytes += body.length;
      return route.fulfill({ status: 206, body }).catch(() => undefined);
    }
    return route.fulfill({ json: path.endsWith(scene.id) ? scene : [] });
  });
  // Once: a second load would count its reads too.
  await page.goto("/scene.html#" + scene.id);
  return { reads, file, canvas: page.locator(".stage canvas") };
}
/** Share of a piece of the picture that is the floor, of any level. */
async function covered(page: Page) {
  const { width, height } = page.viewportSize()!;
  // Clear of the spinner in the middle, the buttons and the horizon.
  const clip = { x: width / 2 - 60, y: height * 0.62, width: 120, height: 110 };
  const shot = (await page.screenshot({ clip })).toString("base64");
  return page.evaluate(async (png) => {
    const bitmap = await createImageBitmap(
      await (await fetch("data:image/png;base64," + png)).blob(),
    );
    const ctx = new OffscreenCanvas(120, 110).getContext("2d")!;
    ctx.drawImage(bitmap, 0, 0);
    const px = ctx.getImageData(0, 0, 120, 110).data;
    let n = 0;
    for (let i = 0; i < px.length; i += 4)
      if (Math.max(px[i]!, px[i + 1]!) > 100 && px[i + 2]! < 80) n++;
    return n / (px.length / 4);
  }, shot);
}

test("sharpens near the camera in parts, with one request for four blocks", async ({ page }) => {
  test.setTimeout(90_000);
  const { reads, file, canvas } = await open(page, 256, () => undefined);
  await expect(canvas).toHaveAttribute("data-blocks", /:/, { timeout: 40_000 });
  await canvas.focus();
  for (let i = 0; i < 14; i++) await page.keyboard.press("+");
  await expect(canvas).toHaveAttribute("data-blocks-busy", "0", { timeout: 20_000 });
  const shown = (await canvas.getAttribute("data-blocks"))!.split(" ");
  // Blocks of the last level near the camera, larger ones elsewhere.
  const ids = shown.map((key) => Number(key.split(":")[1]));
  expect(ids.some((id) => id >= 21)).toBe(true);
  expect(ids.some((id) => id < 21)).toBe(true);
  expect(reads.fine).toBe(0);
  expect(reads.bytes).toBeLessThan(file.length + 70_000);
  expect(reads.ranges).toBeLessThan(2 + (ids.length + 21) / 2);
  await page.screenshot({ path: test.info().outputPath("near.png") });
});

test("keeps the coarse place on screen while parts are slow or fail", async ({ page }) => {
  test.setTimeout(90_000);
  let n = 0;
  const { canvas } = await open(page, 256, async (route) => {
    // Every third read is lost; the file's index is the first.
    if (++n > 1 && n % 3 === 0) return route.abort();
    await new Promise((done) => setTimeout(done, 150));
  });
  await expect(canvas).toHaveAttribute("data-real-lod", "0", { timeout: 40_000 });
  await canvas.focus();
  let least = 1;
  for (let i = 0; i < 40; i++) {
    await page.keyboard.press(i < 12 ? "+" : "ArrowLeft");
    if (i >= 12) least = Math.min(least, await covered(page));
  }
  expect(least).toBeGreaterThan(0.97);
  await expect(canvas).toHaveAttribute("data-blocks-busy", "0", { timeout: 40_000 });
  expect(await covered(page)).toBeGreaterThan(0.97);
});

test("goes back to the plain model when the server can't send parts", async ({ page }) => {
  test.setTimeout(90_000);
  const { canvas, reads } = await open(page, 256, (route) => route.fulfill({ body: "all" }));
  await expect(canvas).toHaveAttribute("data-real-lod", "1", { timeout: 60_000 });
  expect(reads.fine).toBe(1);
});

test.describe("on a phone", () => {
  test.use({
    viewport: { width: 393, height: 760 },
    hasTouch: true,
    isMobile: true,
    userAgent:
      "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/143.0.0.0 Mobile/15E148 Safari/604.1",
  });
  test("never holds more than its limit", async ({ page }) => {
    test.setTimeout(90_000);
    // 85 blocks counted as 2048 px pages: 1.9 GB in all, 448 MB allowed.
    const { canvas } = await open(page, 2048, () => undefined);
    await expect(canvas).toHaveAttribute("data-blocks", /:/, { timeout: 40_000 });
    await canvas.focus();
    let most = 0;
    for (let i = 0; i < 40; i++) {
      await page.keyboard.press(i < 14 ? "+" : "ArrowLeft");
      most = Math.max(most, Number(await canvas.getAttribute("data-blocks-mb")));
      await page.waitForTimeout(60);
    }
    await expect(canvas).toHaveAttribute("data-blocks-busy", "0", { timeout: 20_000 });
    most = Math.max(most, Number(await canvas.getAttribute("data-blocks-mb")));
    expect(most).toBeGreaterThan(200);
    expect(most).toBeLessThanOrEqual(448);
    expect(await covered(page)).toBeGreaterThan(0.97);
  });
});

test("leaves the line to the coarse model that opens the place", async ({ page }) => {
  test.setTimeout(90_000);
  const starts: number[] = [];
  let arrive: () => void = () => undefined;
  const coarse = new Promise<void>((done) => (arrive = done));
  const { canvas } = await open(
    page,
    256,
    (route) => void starts.push(Number(/\d+/.exec(route.request().headers().range ?? "")?.[0])),
    coarse,
  );
  await expect.poll(() => starts.length, { timeout: 40_000 }).toBeGreaterThan(0);
  await page.waitForTimeout(1500);
  expect(starts.every((start) => start === 0)).toBe(true);
  arrive();
  await expect(canvas).toHaveAttribute("data-blocks", /:/, { timeout: 20_000 });
});
