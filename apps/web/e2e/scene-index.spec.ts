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
  const list = page.getByRole("list");
  const cards = list.getByRole("link");
  await expect(cards).toHaveCount(3);
  await expect(cards.first()).toHaveAttribute("href", "scene.html#" + live.id);
  await expect(cards.first().getByText("Live")).toBeVisible();
  await expect(list.getByText("Live", { exact: true })).toHaveCount(1);
  await expect(list.getByText("Simulated")).toHaveCount(2);
  await expect(cards.nth(1)).toContainText("Studio");
  await expect(cards.nth(1).locator("img")).toHaveCount(0);
  await expect(page.locator(".stage,footer")).toHaveCount(0);
  expect(snapshots).toBe(0);
  if (shots)
    await list
      .locator("img")
      .evaluateAll((images) =>
        Promise.all(images.map((img) => (img as HTMLImageElement).decode())),
      );
  await shot(page, "index");
  await cards.nth(1).click();
  await expect(page.getByRole("heading", { name: idle.name })).toBeVisible();
  await expectOffline();
  await expect(page.getByRole("slider")).toHaveCount(0);
  await page.goBack();
  await expect(cards).toHaveCount(3);
  await expect(page.locator(".stage,footer")).toHaveCount(0);
});

test("an empty catalog shows only the empty state", async ({ page }) => {
  await operator(page);
  await page.route("**/api/v1/scenes", (route) => route.fulfill({ json: [] }));
  await page.goto("/scene.html");
  await expect(page.getByRole("heading")).toHaveText("First place");
  await expect(page.locator(".stage,footer,form,ul")).toHaveCount(0);
  await shot(page, "index-empty");
});

test("a rejected token can be replaced in the shared setting", async ({ page }) => {
  const token = randomUUID();
  await page.route("**/api/v1/scenes", async (route) => {
    const valid = (await route.request().headerValue("authorization")) === "Bearer " + token;
    await route.fulfill(valid ? { json: [] } : { status: 401 });
  });
  await page.goto("/scene.html");
  await page.getByRole("button", { name: "Use token" }).click();
  const field = page.getByLabel("Write token");
  await expect(field).toHaveAttribute("type", "password");
  await expect(page.locator(".stage,footer")).toHaveCount(0);
  await shot(page, "index-token");
  await field.fill(token);
  await field.press("Enter");
  await expect(page.getByText("First place")).toBeVisible();
  await page.reload();
  await expect(page.getByText("First place")).toBeVisible();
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
  await expect(page.getByText("First place")).toBeVisible();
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
  await expect(page.getByText("First place")).toBeVisible();
  await page.reload();
  await expect(page.getByText("First place")).toBeVisible();
});
