import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { glb } from "../src/scene/layers/glbFixture";

// Chrome on an iPhone: its user agent has no "Version/", and its page is closed when two
// finished models with full-size pages take more memory than a phone has.
test.use({
  viewport: { width: 393, height: 760 },
  deviceScaleFactor: 1,
  hasTouch: true,
  isMobile: true,
  userAgent:
    "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/143.0.0.0 Mobile/15E148 Safari/604.1",
  trace: "off",
});

/** A floor and two walls, each vertex with a place in the picture. */
function corner() {
  const sides = [
    [
      [0, 0, 0],
      [4, 0, 0],
      [0, 0, 3],
    ],
    [
      [0, 0, 0],
      [4, 0, 0],
      [0, 2.4, 0],
    ],
    [
      [0, 0, 0],
      [0, 0, 3],
      [0, 2.4, 0],
    ],
  ];
  const n = 12;
  const at: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];
  for (const [o, u, v] of sides) {
    const first = at.length / 3;
    for (let j = 0; j <= n; j++)
      for (let i = 0; i <= n; i++) {
        for (let k = 0; k < 3; k++) at.push(o![k]! + (u![k]! * i) / n + (v![k]! * j) / n);
        uvs.push(i / n, j / n);
      }
    for (let j = 0; j < n; j++)
      for (let i = 0; i < n; i++) {
        const p = first + j * (n + 1) + i;
        indices.push(p, p + 1, p + n + 1, p + 1, p + n + 2, p + n + 1);
      }
  }
  return { at, uvs, indices };
}

test("finished models keep their photo colours and fit a phone", async ({ page }) => {
  test.setTimeout(120_000);
  const scene = {
    id: randomUUID(),
    version: 7,
    name: "Game room",
    createdAt: "2026-12-31T19:49:33Z",
  };
  const jpeg = async (side: number) =>
    Buffer.from(
      await page.evaluate(async (size) => {
        const canvas = new OffscreenCanvas(size, size);
        const ctx = canvas.getContext("2d")!;
        ctx.fillStyle = "#c0392b";
        ctx.fillRect(0, 0, size, size);
        const blob = await canvas.convertToBlob({ type: "image/jpeg", quality: 0.8 });
        const bytes = new Uint8Array(await blob.arrayBuffer());
        let text = "";
        for (let i = 0; i < bytes.length; i += 8192)
          text += String.fromCharCode(...bytes.subarray(i, i + 8192));
        return btoa(text);
      }, side),
      "base64",
    );
  const { at, uvs, indices } = corner();
  const coarse = Buffer.from(glb(at, indices, { uvs, jpeg: await jpeg(1024) }));
  const fine = Buffer.from(glb(at, indices, { uvs, jpeg: await jpeg(8192) }));
  const elements = [0, 1].flatMap((scan) => {
    const sensor = randomUUID();
    // Full photos read from the recording are stored after the model they are already in.
    const full = {
      id: `kf:${sensor}:full00001`,
      version: 101 + scan,
      layer: "photo",
      class: "keyframe",
      source: "capture",
      createdAt: scene.createdAt,
      pose: [2, 1.2, 1.5, 0, 0, 0, 1],
      bounds: [0, 0, 0, 4, 2.4, 3],
      provenance: "observed",
      evidenceRefs: [],
    };
    const models = [0, 1].map((lod) => ({
      id: `real:${sensor}:lod${String(lod)}`,
      version: 1 + 2 * scan + lod,
      layer: "real",
      class: "mesh-lod",
      lod,
      createdAt: scene.createdAt,
      pose: [scan * 0.05, 0, 0, 0, 0, 0, 1],
      bounds: [0, 0, 0, 4, 2.4, 3],
      provenance: "inferred",
      url: "/previews/" + String(1 + 2 * scan + lod),
      evidenceRefs: [],
    }));
    return [...models, full];
  });
  await page.addInitScript((writeToken) => {
    localStorage.setItem("twin.settings.v1", JSON.stringify({ state: { writeToken }, version: 3 }));
  }, randomUUID());
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/scenes")) return route.fulfill({ json: [scene] });
    if (path.endsWith("/active") || path.endsWith("/sensors")) return route.fulfill({ json: [] });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], elements, events: [], scans: [] } });
    if (path.endsWith("/lod"))
      return route.fulfill({ json: { version: 0, mesh: [], photoMax: 160 } });
    const version = Number(/\/previews\/(\d+)$/.exec(path)?.[1]);
    if (version) return route.fulfill({ body: version % 2 ? coarse : fine });
    return route.fulfill({ json: path.endsWith(scene.id) ? scene : [] });
  });

  await page.goto("/scene.html");
  const image = page.locator(".scene-thumbnail img");
  await expect(image).toBeVisible();
  const colours = await image.evaluate(async (element: HTMLImageElement) => {
    await element.decode();
    const canvas = new OffscreenCanvas(element.naturalWidth, element.naturalHeight);
    const ctx = canvas.getContext("2d")!;
    ctx.drawImage(element, 0, 0);
    const px = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    let red = 0;
    let white = 0;
    for (let i = 0; i < px.length; i += 4) {
      if (px[i + 3]! < 250) continue;
      if (px[i]! > 150 && px[i + 1]! < 90) red++;
      else if (px[i + 1]! > 230) white++;
    }
    return { red, white };
  });
  expect(colours.red).toBeGreaterThan(5000);
  expect(colours.white).toBe(0);

  await page.goto("/scene.html#" + scene.id);
  await page.reload();
  const stage = page.locator(".stage");
  // One scan in full detail, the other light.
  await expect(stage.locator("canvas")).toHaveAttribute("data-real-lod", /^(0 1|1 0)$/, {
    timeout: 60_000,
  });
  const cap = Number(await stage.getAttribute("data-gpu-cap-mb"));
  await expect
    .poll(async () => Number(await stage.getAttribute("data-gpu-mb")))
    .toBeGreaterThan(50);
  expect(Number(await stage.getAttribute("data-gpu-mb"))).toBeLessThan(cap / 2);
  // Their bare depth is never drawn over the models.
  await expect(stage.locator("canvas")).toHaveAttribute("data-real-live", "false");
  // Back from another app: no focus ring around the room, and it fades out at its foot.
  const canvas = stage.locator("canvas");
  await canvas.tap();
  await canvas.evaluate((element) => element.dispatchEvent(new FocusEvent("blur")));
  await expect(canvas).toHaveCSS("outline-style", "none");
  await expect(canvas).toHaveCSS("mask-image", /linear-gradient/);
  await page.screenshot({ path: "test-results/iphone-room.png" });
});
