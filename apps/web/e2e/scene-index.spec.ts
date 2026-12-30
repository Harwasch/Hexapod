import { encode } from "@twin/live";
import { captureUX } from "./sceneShots";
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { resolve } from "node:path";
import { trackRoomRetries } from "./sceneOffline";

const shots = process.env.SCENE_INDEX_SHOTS === "1";
const root = resolve(import.meta.dirname, "../../..");
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

async function shot(page: Page, name: string) {
  if (!shots) return;
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({
    path: resolve(root, "docs/images/live-reality/" + name + ".jpg"),
    quality: 80,
  });
}

async function operator(page: Page) {
  await page.addInitScript((writeToken) => {
    localStorage.setItem("twin.settings.v1", JSON.stringify({ state: { writeToken }, version: 3 }));
  }, randomUUID());
}

test("live and idle scenes open by hash and Back releases the room", async ({ page }) => {
  await operator(page);
  const expectOffline = await trackRoomRetries(page);
  const live = {
    id: randomUUID(),
    name: "Living room",
    createdAt: "2026-12-20T12:00:00Z",
    version: 0,
    captureId: "scan",
  };
  const idle = { id: randomUUID(), name: "Studio", createdAt: "2026-12-19T12:00:00Z", version: 0 };
  const earlier = {
    ...live,
    id: randomUUID(),
    name: "Reading corner",
    createdAt: "2026-12-16T12:00:00Z",
    captureId: "corner",
  };
  const linked = [live, earlier];
  if (shots) {
    // The same simulated cameras as the local room demo, as linked site thumbnails.
    for (const [index, scene] of linked.entries()) {
      const jpeg = execFileSync(
        ".venv/bin/python",
        [
          "-c",
          `
from sim.room import BASE, FIXED, render
import cv2, sys
rgb, _ = render(BASE, FIXED[${String(index)}], 540)
sys.stdout.buffer.write(cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))[1])
`,
        ],
        { cwd: resolve(root, "tools/live") },
      );
      await page.route("**/" + scene.id + ".jpg", (route) =>
        route.fulfill({ body: jpeg, contentType: "image/jpeg" }),
      );
    }
  }
  let snapshots = 0;
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/scenes")) return route.fulfill({ json: [earlier, idle, live] });
    if (path.endsWith("/active")) return route.fulfill({ json: [live.id] });
    if (path.endsWith("/sensors"))
      return route.fulfill({ json: path.includes(idle.id) ? [] : [{ simulated: true }] });
    if (path.endsWith("/captures"))
      return route.fulfill({ json: linked.map((s) => ({ id: s.captureId, siteId: s.id })) });
    if (path.endsWith("/sites"))
      return route.fulfill({
        json: linked.map((s) => ({ id: s.id, thumbnailUrl: shots ? "/" + s.id + ".jpg" : null })),
      });
    if (path.endsWith("/snapshot")) {
      snapshots++;
      return route.fulfill({ json: { scene: idle, sensors: [], elements: [], events: [] } });
    }
    return route.fulfill({ status: 503 });
  });
  await page.goto("/scene.html");
  await expect(page.getByRole("link", { name: "Teloverse" })).toHaveAttribute("href", "scene.html");
  const list = page.getByRole("list");
  const cards = list.getByRole("link");
  await expect(cards).toHaveCount(3);
  await expect(cards.first()).toHaveAttribute("href", "scene.html#" + live.id);
  await expect(cards.first().getByText("Live")).toBeVisible();
  await expect(list.getByText("Live", { exact: true })).toHaveCount(1);
  await expect(list.getByText("Simulated")).toHaveCount(2);
  // A place without a scan follows the two scanned rooms.
  await expect(cards.nth(1)).toContainText("Reading corner");
  const studio = cards.getByRole("heading", { name: "Studio" });
  await expect(studio).toBeVisible();
  const empty = cards.filter({ has: page.getByRole("heading", { name: "Studio" }) });
  await expect(empty.locator("img")).toHaveCount(0);
  await expect(page.locator(".stage,footer")).toHaveCount(0);
  expect(snapshots).toBe(0);
  if (shots)
    await list
      .locator("img")
      .evaluateAll((images) =>
        Promise.all(images.map((img) => (img as HTMLImageElement).decode())),
      );
  await shot(page, "index");
  await empty.click();
  await expect(page.getByRole("heading", { name: idle.name })).toBeVisible();
  await expectOffline();
  await expect(page.getByRole("slider")).toHaveCount(0);
  await page.goBack();
  await expect(cards).toHaveCount(3);
  await expect(page.locator(".stage,footer")).toHaveCount(0);
});

test("one to many places stay centred, with a full row for the newest scan on a phone", async ({
  page,
}) => {
  await operator(page);
  const places = Array.from({ length: 12 }, (_, i) => ({
    id: randomUUID(),
    name: i === 0 ? "A very long room name ".repeat(6) : "Room " + String(i),
    createdAt: new Date(Date.now() - i * 86400000).toISOString(),
    version: 0,
  }));
  let count = 1;
  await page.route("**/api/v1/**", (route) =>
    route.fulfill({
      json: route.request().url().endsWith("/scenes") ? places.slice(0, count) : [],
    }),
  );
  for (count of [1, 2, 3, 4, 12]) {
    await page.goto("/scene.html");
    const cards = page.locator(".place-link");
    await expect(cards).toHaveCount(count);
    for (const [width, height] of [
      [390, 844],
      [1440, 900],
    ] as const) {
      await page.setViewportSize({ width, height });
      await expect(cards.first().locator(".card-frame")).toBeVisible();
      const targets = await page.locator(".scene-cards li").evaluateAll((cards) =>
        cards.map((card) => {
          const name = card.querySelector("h2")!.getBoundingClientRect();
          const more = card.querySelector(".place-menu button")!.getBoundingClientRect();
          return {
            gap: more.left - name.right,
            offset: more.top + more.height / 2 - name.top - name.height / 2,
            size: Math.min(more.width, more.height),
            overflow: more.right - card.getBoundingClientRect().right,
          };
        }),
      );
      for (const { gap, offset, size, overflow } of targets) {
        expect(size).toBeGreaterThanOrEqual(44);
        expect(Math.abs(offset)).toBeLessThan(1);
        // Firefox rounds the two touching edges separately (−0.00003 CSS px).
        expect(gap).toBeGreaterThanOrEqual(-0.5);
        expect(gap).toBeLessThan(12);
        expect(overflow).toBeLessThan(1);
      }
      const first = (await cards.first().boundingBox())!;
      if (width === 390 || count === 1) {
        expect(first.width).toBeGreaterThan(width * 0.9);
        expect(Math.abs(first.x + first.width / 2 - width / 2)).toBeLessThan(2);
      }
      if (count > 1) {
        const next = (await cards.nth(1).boundingBox())!;
        expect(first.width * first.height).toBeGreaterThan(next.width * next.height);
        if (width === 390) expect(next.y).toBeGreaterThanOrEqual(first.y + first.height);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
      await expect(page.locator(".new-place")).toBeInViewport({ ratio: 1 });
    }
  }
  const first = page.locator(".place-link").first();
  const menu = page.locator(".scene-cards .place-menu > button").first();
  if (await page.evaluate(() => matchMedia("(hover: hover)").matches)) {
    await expect(menu).toHaveCSS("opacity", "0");
    await first.hover();
    await expect(menu).toHaveCSS("opacity", "1");
    await page.mouse.move(0, 0);
  } else {
    await expect(menu).toHaveCSS("opacity", "1");
  }
  await first.focus();
  await expect(menu).toHaveCSS("opacity", "1");
  await page.clock.install();
  await first.dispatchEvent("pointerdown", { pointerType: "touch", clientX: 20, clientY: 20 });
  await first.dispatchEvent("pointermove", { pointerType: "touch", clientX: 28, clientY: 28 });
  await page.clock.fastForward(550);
  await expect(page.locator(".place-options")).toHaveCount(0);
  await first.dispatchEvent("pointerup", { pointerType: "touch" });
  await first.dispatchEvent("pointerdown", { pointerType: "touch", clientX: 20, clientY: 20 });
  await first.dispatchEvent("pointermove", { pointerType: "touch", clientX: 24, clientY: 25 });
  await expect(page.getByRole("button", { name: /^Delete / })).toBeVisible();
  await first.dispatchEvent("pointerup", { pointerType: "touch" });
  await first.dispatchEvent("click");
  expect(new URL(page.url()).hash).toBe("");
  await page.keyboard.press("Escape");
  await expect(page.locator(".place-options")).toHaveCount(0);
});

test("an empty catalog shows only the empty state", async ({ page }) => {
  await operator(page);
  await page.route("**/api/v1/scenes", (route) => route.fulfill({ json: [] }));
  await page.goto("/scene.html");
  await expect(page.getByRole("heading")).toHaveText("No places");
  await expect(page.locator(".stage,footer,form,ul")).toHaveCount(0);
  await expect(page.locator(".empty-room")).toBeVisible();
  await expect(page.getByRole("button", { name: "Scan", exact: true })).toHaveText("Scan");
  await shot(page, "index-empty");
});

test("a rejected token can be replaced in the shared setting", async ({ page }) => {
  const token = randomUUID();
  await page.route("**/api/v1/scenes", async (route) => {
    const valid = (await route.request().headerValue("authorization")) === "Bearer " + token;
    await route.fulfill(valid ? { json: [] } : { status: 401 });
  });
  await page.goto("/scene.html");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Use token" })).toHaveCount(0);
  await page.goto("/scene.html?token");
  await page.getByRole("button", { name: "Use phone" }).click();
  await page.getByRole("button", { name: "Use token" }).click();
  const field = page.getByLabel("Write token");
  await expect(field).toHaveAttribute("type", "password");
  await expect(page.locator(".stage,footer")).toHaveCount(0);
  await shot(page, "index-token");
  await field.fill(token);
  await field.press("Enter");
  await expect(page.getByText("No places")).toBeVisible();
  await page.reload();
  await expect(page.getByText("No places")).toBeVisible();
});

test("a missing scene links back to the index without requesting a room grant", async ({
  page,
}) => {
  await operator(page);
  const paths: string[] = [];
  const id = randomUUID();
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    paths.push(path);
    return route.fulfill(path.endsWith("/scenes") ? { json: [] } : { status: 404 });
  });
  await page.goto("/scene.html#" + id);
  await expect(page.getByText("Place not found")).toBeVisible();
  await expect(page.locator(".stage,footer")).toHaveCount(0);
  expect(paths).toEqual(["/api/v1/scenes/" + id + "/snapshot"]);
  await shot(page, "not-found");
  await page.getByRole("link", { name: "Places" }).click();
  await expect(page.getByText("No places")).toBeVisible();
});

test("phone approval signs the browser in and survives reload", async ({ page }) => {
  const pollToken = randomUUID();
  const token = randomUUID();
  const qrSvg = execFileSync(
    ".venv/bin/python",
    [
      "-c",
      `import segno
print(segno.make("hex://authorize?code=ABCD2345",error="m").svg_inline(border=2,light="#fff",omitsize=True))`,
    ],
    { cwd: resolve(root, "apps/api"), encoding: "utf8" },
  );
  let approved = false;
  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    if (req.url().endsWith("/browser"))
      return route.fulfill({
        json: {
          code: "ABCD-2345",
          qrSvg,
          pollToken,
          expiresAt: new Date(Date.now() + 120000).toISOString(),
        },
      });
    if (req.url().endsWith("/poll")) {
      expect(req.postDataJSON()).toEqual({ pollToken });
      return route.fulfill(approved ? { json: { token } } : { status: 202 });
    }
    return route.fulfill(
      (await req.headerValue("authorization")) === "Bearer " + token
        ? { json: [] }
        : { status: 401 },
    );
  });
  await page.goto("/scene.html");
  await page
    .getByRole("img", { name: "Sign in with iPhone" })
    .evaluate((el) => (el as HTMLImageElement).decode());
  await captureUX(page, "sign-in");
  approved = true;
  await expect(page.getByText("No places")).toBeVisible();
  await page.reload();
  await expect(page.getByText("No places")).toBeVisible();
});

/** Torn floor and two incomplete walls, away from the origin. The detached patch
 * has more area than a chair. Counting it in the bounds would shrink the whole room. */
async function raggedScan() {
  const { Document, NodeIO } = await import("@gltf-transform/core");
  const doc = new Document();
  const buffer = doc.createBuffer();
  const xyz: number[] = [],
    colors: number[] = [];
  function surface(w: number, h: number, at: (x: number, y: number) => number[], color: number[]) {
    for (let x = 0; x < w; x++) {
      for (let y = 0; y < h; y++) {
        const noise = Math.sin(87 * x + 17 * y);
        if (noise > 0.98 || (y > h - 3 && noise < -0.4) || (x > w - 3 && noise < 0)) continue;
        const a = at(x, y),
          b = at(x + 1, y),
          c = at(x, y + 1),
          d = at(x + 1, y + 1);
        xyz.push(...a, ...c, ...b, ...b, ...c, ...d);
        for (let i = 0; i < 6; i++) colors.push(...color.map((v) => v * (1 + 0.08 * noise)));
      }
    }
  }
  surface(32, 24, (x, z) => [x, 0, z], [0.56, 0.32, 0.16]);
  surface(32, 14, (x, y) => [x, y, 0], [0.72, 0.69, 0.62]);
  surface(24, 14, (z, y) => [0, y, z], [0.37, 0.53, 0.62]);
  surface(12, 6, (x, z) => [x + 4, 4, z + 3], [0.15, 0.32, 0.34]);
  surface(12, 4, (x, y) => [x + 4, y, 9], [0.08, 0.19, 0.22]);
  surface(10, 10, (x, y) => [x + 230, y + 80, 110], [1, 0, 0]);
  const attribute = (values: number[]) =>
    doc.createAccessor().setType("VEC3").setBuffer(buffer).setArray(new Float32Array(values));
  const primitive = doc
    .createPrimitive()
    .setAttribute("POSITION", attribute(xyz.map((v) => v / 5)))
    .setAttribute("COLOR_0", attribute(colors));
  doc
    .createScene()
    .addChild(
      doc
        .createNode()
        .setTranslation([26, 3, -34])
        .setMesh(doc.createMesh().addPrimitive(primitive)),
    );
  return Buffer.from(await new NodeIO().writeBinary(doc));
}

test("a ragged scan fills the middle of the card and reuses the rendered picture", async ({
  page,
  browserName,
}) => {
  await operator(page);
  const scene = {
    id: randomUUID(),
    version: 7,
    name: "Workshop",
    createdAt: "2026-12-24T13:00:00Z",
  };
  const glb = await raggedScan();
  let reads = 0;
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/scenes")) return route.fulfill({ json: [scene] });
    if (path.endsWith("/missing/snapshot")) return route.fulfill({ status: 404 });
    if (path.endsWith("/snapshot"))
      return route.fulfill({
        json: {
          scene,
          elements: [
            {
              id: "real:scan",
              layer: "real",
              class: "mesh-lod",
              lod: 0,
              bounds: [],
              url: "/previews/7",
              evidenceRefs: [],
            },
          ],
        },
      });
    if (path.endsWith("/previews/7")) {
      reads++;
      return route.fulfill({ body: glb, contentType: "model/gltf-binary" });
    }
    return route.fulfill({ json: [] });
  });
  await page.goto("/scene.html");
  const image = page.locator(".scene-thumbnail img");
  await expect(image).toBeVisible();
  const cover = page.locator(".scene-thumbnail");
  const rect = await cover.boundingBox();
  const viewport = page.viewportSize()!;
  expect(rect!.width).toBeGreaterThan(Math.min(viewport.width, viewport.height) * 0.65);
  expect(Math.abs(rect!.x + rect!.width / 2 - viewport.width / 2)).toBeLessThan(2);
  await cover.click({ button: "right" });
  await expect(page.getByRole("button", { name: /^Delete / })).toBeVisible();
  await page.keyboard.press("Escape");
  const stats = await image.evaluate(async (element: HTMLImageElement) => {
    await element.decode();
    const canvas = document.createElement("canvas");
    const w = (canvas.width = 320),
      h = (canvas.height = 240);
    const ctx = canvas.getContext("2d")!;
    const sheet = element.classList.contains("scene-turn");
    ctx.drawImage(
      element,
      sheet ? -2 * w : 0,
      sheet ? -h : 0,
      sheet ? 5 * w : w,
      sheet ? 3 * h : h,
    );
    const pixels = ctx.getImageData(0, 0, w, h).data;
    let count = 0,
      left = w,
      right = 0,
      top = h,
      bottom = 0;
    for (let i = 0; i < w * h; i++) {
      if (pixels[4 * i + 3]! < 128) continue;
      const x = i % w,
        y = Math.floor(i / w);
      left = Math.min(left, x);
      right = Math.max(right, x);
      top = Math.min(top, y);
      bottom = Math.max(bottom, y);
      count++;
    }
    return {
      coverage: count / (w * h),
      width: (right - left) / w,
      x: (right + left) / (2 * w),
      y: (top + bottom) / (2 * h),
    };
  });
  expect(stats.coverage).toBeGreaterThan(0.2);
  expect(stats.width).toBeGreaterThan(0.7);
  expect(Math.abs(stats.x - 0.5)).toBeLessThan(0.05);
  expect(Math.abs(stats.y - 0.5)).toBeLessThan(0.05);
  // WebKit's private context can evict all Cache Storage entries on reload.
  // Follow the same open/Back path as the list, checking the cache itself as well.
  expect(
    await page.evaluate(async (id) => !!(await caches.match("/place-cards/" + id)), scene.id),
  ).toBe(true);
  await page.evaluate(() => {
    location.hash = "missing";
  });
  await expect(page.getByText("Place not found")).toBeVisible();
  await page.goBack();
  await expect(image).toBeVisible();
  expect(reads).toBe(1);
  if (browserName !== "webkit") {
    await page.reload();
    await expect(image).toBeVisible();
    expect(reads).toBe(1);
  }
  if (!(await page.evaluate(() => matchMedia("(hover: hover) and (pointer: fine)").matches))) {
    await expect(image).toHaveClass("scene-still");
    return;
  }
  const initial = await image.evaluate((el) => getComputedStyle(el).transform);
  await page.locator(".scene-thumbnail").hover({ position: { x: 40, y: 100 } });
  await expect.poll(() => image.evaluate((el) => getComputedStyle(el).transform)).not.toBe(initial);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(() => image.evaluate((el) => getComputedStyle(el).transform)).toBe(initial);
});

for (const gap of [false, true]) {
  test(
    "card preserves a keyframe mid-tone " +
      (gap ? "across a depth gap" : "on directly projected pixels"),
    async ({ page }) => {
      await operator(page);
      await page.emulateMedia({ reducedMotion: "reduce" });
      const rgb = [156, 124, 92];
      const jpeg = await page.evaluate((rgb) => {
        const c = document.createElement("canvas");
        c.width = 640;
        c.height = 480;
        const ctx = c.getContext("2d")!;
        ctx.fillStyle = "rgb(" + rgb.join(",") + ")";
        ctx.fillRect(0, 0, c.width, c.height);
        return c.toDataURL("image/jpeg", 1).split(",")[1]!;
      }, rgb);
      const header = Buffer.alloc(24 + 32 * 24 * 2);
      header.write("T2KF");
      header.writeUInt16LE(32, 4);
      header.writeUInt16LE(24, 6);
      [0.8, (0.8 * 4) / 3, 0.5, 0.5].forEach((v, i) => header.writeFloatLE(v, 8 + 4 * i));
      for (let y = 0; y < 24; y++)
        for (let x = 0; x < 32; x++) {
          if (gap && x >= 12 && x < 20 && y >= 9 && y < 15) continue;
          header.writeUInt16LE(2000, 24 + 2 * (32 * y + x));
        }
      const photo = Buffer.concat([header, Buffer.from(jpeg, "base64")]);
      const wall = Buffer.from(
        encode({
          kind: "add",
          ms: 1,
          anchor: 1,
          color: 0,
          values: [-0.75, -0.6, -2, 0.75, -0.6, -2, 0.75, 0.6, -2, -0.75, 0.6, -2],
          indices: [0, 1, 2, 0, 2, 3],
        }),
      );
      const scene = {
        id: randomUUID(),
        version: 2,
        name: "Swatch",
        createdAt: new Date().toISOString(),
      };
      const elements = [
        {
          id: "sample",
          layer: "photo",
          class: "keyframe",
          pose: [0, 0, 0, 0, 0, 0, 1],
          version: 1,
        },
      ];
      await page.route("**/api/v1/**", (r) => {
        const path = new URL(r.request().url()).pathname;
        if (path.endsWith("/scenes")) return r.fulfill({ json: [scene] });
        if (path.endsWith("/snapshot")) return r.fulfill({ json: { scene, elements } });
        if (path.endsWith("/lod"))
          return r.fulfill({
            json: { version: 2, mesh: [{ level: 0, triangles: 2, path: "/wall" }] },
          });
        if (path.endsWith("/wall")) return r.fulfill({ body: wall });
        if (path.endsWith("/previews/1")) return r.fulfill({ body: photo });
        return r.fulfill({ json: [] });
      });
      await page.goto("/scene.html");
      const image = page.locator(".scene-still");
      await expect(image).toBeVisible();
      const pixel = await image.evaluate(async (img: HTMLImageElement) => {
        await img.decode();
        const ctx = document.createElement("canvas").getContext("2d")!;
        ctx.drawImage(img, -img.naturalWidth / 2, -img.naturalHeight / 2);
        return Array.from(ctx.getImageData(0, 0, 1, 1).data);
      });
      expect(pixel[3]).toBe(255);
      // The card passes through two lossy codecs (JPEG then WebP).
      for (const [i, channel] of rgb.entries())
        expect(Math.abs(pixel[i]! - channel), JSON.stringify(pixel)).toBeLessThanOrEqual(4);
    },
  );
}

test("an unfinished scan draws only when absent from the active list", async ({ page }) => {
  await operator(page);
  await page.emulateMedia({ reducedMotion: "reduce" });
  const room = () => ({
    id: randomUUID(),
    scanId: randomUUID(),
    version: 4,
    stoppedAt: null,
    name: "Room",
    createdAt: new Date().toISOString(),
  });
  const stale = room(),
    live = room();
  // Back from a live place should stay on the index.
  await page.addInitScript(
    ({ id, scanId }) => sessionStorage.setItem("scene-follow:" + id, scanId),
    live,
  );
  const snapshots: string[] = [];
  const glb = await raggedScan();
  await page.route("**/api/v1/**", (r) => {
    const path = new URL(r.request().url()).pathname;
    if (path.endsWith("/scenes")) return r.fulfill({ json: [stale, live] });
    if (path.endsWith("/active")) return r.fulfill({ json: [live.id] });
    if (path.endsWith("/snapshot")) {
      const scene = path.includes(stale.id) ? stale : live;
      snapshots.push(scene.id);
      return r.fulfill({
        json: {
          scene,
          elements: [
            {
              id: "real:scan",
              layer: "real",
              class: "mesh-lod",
              lod: 0,
              bounds: [],
              url: "/previews/4",
              evidenceRefs: [],
            },
          ],
        },
      });
    }
    if (path.endsWith("/previews/4")) return r.fulfill({ body: glb });
    return r.fulfill({ json: [] });
  });
  await page.goto("/scene.html");
  await expect(page.locator(".scene-live")).toHaveCount(1);
  await expect(page.locator(".scene-still")).toHaveCount(1);
  expect(snapshots).toEqual([stale.id]);
});

test("Undo stays clear of Scan after deleting a place, including the last one", async ({
  page,
}) => {
  await operator(page);
  const scene = {
    id: randomUUID(),
    name: "Studio",
    version: 0,
    createdAt: new Date().toISOString(),
  };
  await page.addInitScript(() =>
    sessionStorage.setItem("scene-undo", JSON.stringify({ id: "deleted", name: "Office" })),
  );
  const deleted = { ...scene, id: "deleted", name: "Office", deletedAt: scene.createdAt };
  await page.route("**/api/v1/scenes?deleted=true", (route) => route.fulfill({ json: [deleted] }));
  for (const rows of [[scene, { ...scene, id: randomUUID(), name: "Loft" }], [scene], []]) {
    await page.route("**/api/v1/scenes", (route) => route.fulfill({ json: rows }));
    await page.goto("/scene.html");
    const scan = page.locator(".new-place");
    const undo = page.locator(".scene-undo");
    await expect(undo).toBeVisible();
    for (const [width, height] of [
      [390, 844],
      [360, 640],
      [844, 390],
      [820, 1180],
      [1440, 900],
    ] as const) {
      await page.setViewportSize({ width, height });
      await expect(undo).toBeInViewport({ ratio: 1 });
      if (rows.length === 2 && width === 390) {
        const summary = page.locator(".scene-deleted summary");
        await expect(summary).toBeVisible();
        const end = await summary.evaluate((node) => node.getBoundingClientRect().bottom);
        expect((await undo.boundingBox())!.y - end).toBeGreaterThanOrEqual(12);
      }
      const bottom = await undo.evaluate((node) => node.getBoundingClientRect().bottom);
      const box = (await scan.boundingBox())!;
      if (!rows.length || box.y > height / 2)
        expect.soft(bottom, String(width)).toBeLessThanOrEqual(box.y);
    }
  }
});

test("a card's place menu ends with one row of policies in reach", async ({ page }) => {
  await operator(page);
  const rows = Array.from({ length: 4 }, (_, i) => ({
    id: randomUUID(),
    name: "Room " + String(i),
    version: 0,
    createdAt: new Date(Date.now() - i * 1000).toISOString(),
  }));
  await page.route("**/api/v1/**", (route) =>
    route.fulfill({ json: route.request().url().endsWith("/scenes") ? rows : [] }),
  );
  await page.goto("/scene.html");
  for (const [width, height] of [
    [360, 640],
    [1440, 900],
  ] as const) {
    await page.setViewportSize({ width, height });
    await page.getByRole("button", { name: "Options for Room 1" }).click();
    const links = page.locator(".place-options a");
    await expect(links).toHaveText(["Report", "Privacy", "Terms"]);
    await expect(links.first()).toHaveAttribute("href", new RegExp("place=" + rows[1]!.id + "$"));
    for (const link of await links.all()) await expect(link).toBeInViewport({ ratio: 1 });
    await page.keyboard.press("Escape");
  }
});

test.describe("Places on a touch screen", () => {
  test.use({ hasTouch: true });
  test("the last row scrolls clear and Scan never covers a resting name", async ({ page }) => {
    await operator(page);
    const places = Array.from({ length: 12 }, (_, i) => ({
      id: randomUUID(),
      name: "Room " + String(i),
      createdAt: new Date().toISOString(),
      version: 0,
    }));
    await page.route("**/api/v1/**", (route) =>
      route.fulfill({ json: route.request().url().endsWith("/scenes") ? places : [] }),
    );
    await page.goto("/scene.html");
    const cards = page.locator(".scene-cards li");
    await expect(cards).toHaveCount(12);
    for (const [width, height] of [
      [390, 844],
      [360, 640],
      [844, 390],
    ] as const) {
      await page.setViewportSize({ width, height });
      await page.evaluate(() => window.scrollTo(0, 0));
      await expect(cards.first().locator(".place-menu > button")).toHaveCSS("opacity", "1");
      const scan = (await page.locator(".new-place").boundingBox())!;
      const fade = await page
        .locator(".scene-browser")
        .evaluate((el) => parseFloat(getComputedStyle(el, "::after").height));
      expect(height - fade).toBeLessThanOrEqual(scan.y - 44);
      const names = await cards
        .locator("h2")
        .evaluateAll((nodes) => nodes.map((el) => el.getBoundingClientRect().bottom));
      if (width < height) expect(names[2]).toBeLessThan(scan.y);
      await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      await expect
        .poll(async () => {
          const status = (await cards.last().locator(".card-status").boundingBox())!;
          return status.y + status.height;
        })
        .toBeLessThan(scan.y - 12);
    }
  });
});
