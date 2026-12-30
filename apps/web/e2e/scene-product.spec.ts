import { captureUX } from "./sceneShots";
import { seekTo, timeMenu } from "./timelineAxis";
import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import type { Snapshot } from "../src/scene/store";
import { trackRoomRetries } from "./sceneOffline";
import { pick as pickView } from "./sceneViews";

const live = resolve(import.meta.dirname, "../../../tools/live");
const shots = process.env.PRODUCT_SHOTS === "1";
const movie = process.env.PRODUCT_MOVIE;
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

test("scan, build High from an older phone, observe a local rebuild and replay the scan", async ({
  page,
  request,
}) => {
  test.setTimeout(150000);
  const state = resolve(tmpdir(), "product-" + randomUUID());
  const env = { ...process.env, LIVE_STATE: state, BROWSER_CAMERA: "off" };
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  // The operator demo has no phone pairing or owner-only model runs. Match browser
  // errors only to the exact requests and statuses verified against the local API.
  const expectedMisses = new Map<string, number>();
  // The dev API has no progress or activity routes until the live-clarity API lands; the web
  // reads them, gets a 404 and stops. TODO(live-clarity): drop this filter once they exist.
  const pending = /\/(progress|activity|improve-options)(\?|$)/;
  page.on("console", (msg) => {
    if (msg.type() !== "error" || pending.test(msg.location().url)) return;
    const status = expectedMisses.get(msg.location().url);
    if (status && msg.text().includes(String(status)) && expectedMisses.delete(msg.location().url))
      return;
    errors.push(msg.text());
  });
  const stage = page.locator(".stage");
  const shot = async (name: string) => {
    if (movie && ["quality", "reality-live", "reality", "history-scan"].includes(name))
      await page.waitForTimeout(1900);
    else if (shots || movie) await page.waitForTimeout(650);
    if (shots)
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/" + name + ".jpg"),
        quality: 69,
      });
  };
  try {
    const { api, scene } = JSON.parse(
      execFileSync(resolve(live, "scripts/dev-up.sh"), ["--demo"], { env, encoding: "utf8" }),
    ) as { api: string; scene: string };
    const path = api + "/scenes/" + scene;
    const snapshot = async () => (await (await request.get(path + "/snapshot")).json()) as Snapshot;
    let empty = shots;
    const cameraOffer = "/api/v1/places/" + scene + "/browser-camera";
    await page.route(
      /\/api\/v1\/(?:scenes\/|places\/[^/]+\/(?:scenes|browser-camera|pairing)$|live\/wake$)/,
      async (route) => {
        const url = new URL(route.request().url());
        const response = await route.fetch({
          url: api + url.pathname.slice("/api/v1".length) + url.search,
        });
        if (url.pathname === "/api/v1/places/" + scene + "/pairing") {
          expect(response.status()).toBe(409);
          expect(await response.json()).toMatchObject({ code: "place_not_phone" });
          expectedMisses.set(url.href, 409);
        }
        if (url.pathname === "/api/v1/scenes/" + scene + "/agent/options") {
          expect(response.status()).toBe(401);
          expectedMisses.set(url.href, 401);
        }
        // This operator has no founder-only Draw access. A different missing
        // resource or an unexpected error must still fail the console check.
        if (url.pathname === "/api/v1/scenes/" + scene + "/draw/status") {
          expect(response.status()).toBe(404);
          expect(await response.json()).toMatchObject({ detail: "draw " + scene + " not found" });
          expectedMisses.set(url.href, 404);
        }
        if (url.pathname === cameraOffer) {
          expect(response.status()).toBe(404);
          expect(await response.json()).toMatchObject({
            detail: "browser camera " + scene + " not found",
          });
          expectedMisses.set(url.href, 404);
        }
        if (url.pathname.endsWith("/sim/manifest") && response.status() === 404) {
          const problem = (await response.json()) as { code: string };
          expect(["not_scanned", "sim_pending"]).toContain(problem.code);
          expectedMisses.set(url.href, 404);
        }
        if (empty && url.pathname.endsWith("/snapshot")) {
          const data = (await response.json()) as Snapshot;
          return route.fulfill({ response, json: { ...data, sensors: [] } });
        }
        if (empty && url.pathname.endsWith("/sensors"))
          return route.fulfill({ response, json: [] });
        await route.fulfill({ response });
      },
    );
    await page.goto("/scene.html#" + scene);
    await expect(page.getByRole("slider", { name: "Time" })).toBeVisible();
    if (empty) {
      await expect(page.getByText("Waiting for phone")).toBeVisible();
      await shot("empty");
      empty = false;
      await expect(page.getByText("Simulated")).toBeVisible();
    }
    const cdp = await page.context().newCDPSession(page);
    if (movie) {
      cdp.on("Page.screencastFrame", ({ data, sessionId, metadata }) => {
        void cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => undefined);
        writeFileSync(
          resolve(movie, String(Math.round((metadata.timestamp ?? 0) * 1000)) + ".jpg"),
          Buffer.from(data, "base64"),
        );
      });
      await cdp.send("Page.startScreencast", {
        format: "jpeg",
        quality: 84,
        maxWidth: 1440,
        maxHeight: 900,
      });
    }
    await stage.locator("canvas").press("ArrowLeft");
    await stage.locator("canvas").press("Home");
    await stage.locator("canvas").blur();
    await shot("ready");
    writeFileSync(resolve(state, "play"), "");
    await expect(stage).toHaveAttribute("data-mesh", /^[1-9]/);
    await expect(stage).toHaveAttribute("data-keyframes", /^[1-9]/);
    await shot("keyframes");
    await expect(stage.locator("canvas")).toHaveAttribute("data-real-textured", /^[1-9]/, {
      timeout: 30000,
    });
    await shot("buildup");
    await captureUX(page, "live-place");
    await page.locator(".camera-open").first().click();
    const detail = page.getByRole("button", { name: "Sensor details" }).first();
    await detail.click();
    await captureUX(page, "sensor-detail");
    await detail.click();
    await page.getByRole("button", { name: "Close panel" }).click();
    const offer = page.waitForResponse((r) => new URL(r.url()).pathname === cameraOffer);
    await page.getByRole("button", { name: "Scan", exact: true }).click();
    await offer;
    await captureUX(page, "add-device");
    await expect(page.getByRole("button", { name: /^Browser/ })).toHaveCount(0);
    await page
      .getByRole("dialog", { name: "Add device" })
      .getByRole("button", { name: "Camera", exact: true })
      .click();
    await expect(page.getByRole("button", { name: "Pair Tapo" })).toBeVisible();
    await page.getByRole("button", { name: "Close" }).click();
    const scanTime = Date.now();
    if (movie) {
      await page.mouse.move(485, 420);
      await page.mouse.down();
      await page.mouse.move(548, 448, { steps: 18 });
      await page.mouse.up();
      await page.getByRole("button", { name: "Place menu" }).click();
      await page.getByRole("button", { name: "Reset camera" }).click();
    }
    await expect
      .poll(async () => (await snapshot()).scene.stoppedAt, {
        intervals: [250],
        timeout: 35000,
      })
      .toBeTruthy();
    await pickView(page, "Model");
    await expect(stage).toHaveAttribute("data-agent-committed", "0");
    await expect(stage).toHaveAttribute("data-agent-empty", "true");
    await expect(page.locator(".agent-key")).toHaveCount(0);
    await shot("objects");
    await pickView(page, "Real");
    const menu = page.getByRole("button", { name: "Place menu" });
    await menu.click();
    await page.getByRole("button", { name: "Improve", exact: true }).click();
    await page.getByRole("switch", { name: "Keep improving" }).click();
    await page.keyboard.press("Escape");
    // No quality choice after Stop: the server builds on its own. A phone on an older app
    // still asks for High, and the API keeps accepting it.
    await expect(page.getByRole("button", { name: /^(Fast|High|Max)/ })).toHaveCount(0);
    await shot("quality");
    // Stop closes the phone scan while Builder can still be publishing its last
    // batch. Compare the rebuild with all of the original tiles, including that batch.
    await expect
      .poll(async () => {
        const { elements } = await snapshot();
        const frames = elements.filter((e) => e.class === "keyframe");
        const tiled = new Set(
          elements.filter((e) => e.class === "spz").flatMap((e) => e.evidenceRefs),
        );
        return frames.length > 0 && frames.every((frame) => tiled.has(frame.id));
      })
      .toBe(true);
    const before = await snapshot();
    await pickView(page, "Shape");
    const build = await request.post(path + "/build", {
      data: { scanId: before.scene.scanId, quality: "high", keepImproving: true },
    });
    expect(build.ok()).toBeTruthy();
    await expect(page.locator('[data-registration="registered"]')).toHaveCount(2, {
      timeout: 30000,
    });
    await expect(page.getByText("Simulated", { exact: true })).toHaveCount(3);
    await expect(stage).toHaveAttribute("data-cameras", "3");
    await expect(page.locator('article[data-level="Watch"]')).toHaveCount(3);
    await shot("observe");
    await expect(stage).toHaveAttribute("data-movers", /person/);
    await expect(stage).toHaveAttribute("data-movers", /pet/);
    await expect(stage).toHaveAttribute("data-moved", "1");
    await page.getByRole("button", { name: "Expand timeline" }).click();
    await expect(page.locator(".trace[data-row=changes] > g").first()).toBeVisible();
    await timeMenu(page, "events");
    await expect(page.getByRole("button", { name: "Jump to Chair moved" })).toBeVisible();
    await page.keyboard.press("Escape");
    await shot("reality-live");
    const changed = async () =>
      (await snapshot()).elements.filter(
        (e) => e.class === "spz" && e.evidenceRefs.some((r) => r.startsWith("change:")),
      );
    await expect.poll(async () => (await changed()).length).toBeGreaterThan(0);
    const after = await snapshot();
    expect(after.scene).toMatchObject({ quality: "high", keepImproving: true, buildJobId: null });
    for (const step of [before, after])
      expect(step.elements.some((e) => e.layer.startsWith("agent/"))).toBe(false);
    for (const tile of await changed()) {
      const old = before.elements.find((e) => e.id === tile.id);
      expect(old).toBeDefined();
      expect(tile.version).toBeGreaterThan(old?.version ?? 0);
      expect((await request.get(path + "/previews/" + String(tile.version))).ok()).toBeTruthy();
    }
    await timeMenu(page, "events");
    await page
      .getByRole("button", { name: /^Jump to .* entered$/ })
      .first()
      .click();
    await expect(stage).toHaveAttribute("data-moved", "0");
    await expect(stage).toHaveAttribute("data-movers", /person/);
    await shot("reality");
    await seekTo(page, scanTime);
    // Seek sends the real instant, within one step.
    await expect
      .poll(async () => Math.abs(Number(await stage.getAttribute("data-at")) - scanTime))
      .toBeLessThan(1000);
    await expect(stage).toHaveAttribute("data-movers", "");
    await expect(stage).toHaveAttribute("data-tiles", "0");
    await expect(stage).toHaveAttribute("data-cameras", "1");
    await pickView(page, "Real");
    await expect(stage.locator("canvas")).toHaveAttribute("data-real-textured", /^[1-9]/);
    await shot("history-scan");
    await page.getByRole("button", { name: "Now", exact: true }).click();
    await expect(stage).toHaveAttribute("data-moved", "1");
    expect((await snapshot()).elements.filter((e) => e.layer.startsWith("agent"))).toEqual([]);
    await expect(stage).toHaveAttribute("data-agent-empty", "true");
    if (movie) await cdp.send("Page.stopScreencast");
    expect(errors).toEqual([]);
  } finally {
    await page.close();
    execFileSync(resolve(live, "scripts/dev-down.sh"), [], { env });
  }
});

test("scenes index opens a room and keeps its history available when the live link fails", async ({
  page,
}) => {
  const expectOffline = await trackRoomRetries(page);
  const scene = {
    id: randomUUID(),
    name: "Living room",
    version: 0,
    createdAt: new Date().toISOString(),
  };
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.emulateMedia({ reducedMotion: "reduce" });
  let release!: () => void;
  const grant = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/token")) {
      await grant;
      await route.fulfill({ body: "", status: 200 });
    } else if (url.pathname.endsWith("/snapshot")) {
      await route.fulfill({ json: { scene, sensors: [], elements: [], events: [] } });
    } else if (url.pathname.endsWith(scene.id)) {
      await route.fulfill({ json: scene });
    } else {
      await route.fulfill({ json: url.pathname.endsWith("/scenes") ? [scene] : [] });
    }
  });
  const token = randomUUID();
  await page.route("**/api/v1/scenes", async (route) => {
    const valid = (await route.request().headerValue("authorization")) === "Bearer " + token;
    await route.fulfill(valid ? { json: [scene] } : { status: 401, json: {} });
  });
  await page.goto("/view.html");
  await expect(page.locator("#scene-list")).toBeHidden();
  await page.evaluate((writeToken) => {
    localStorage.setItem("twin.settings.v1", JSON.stringify({ state: { writeToken }, version: 3 }));
  }, token);
  await page.reload();
  const link = page.locator("#scene-list a");
  await expect(link).toHaveAttribute("href", "scene.html#" + scene.id);
  await link.click();
  await expect(page.getByRole("heading", { name: scene.name })).toBeVisible();
  await expect(page.getByRole("status", { name: "Connecting" })).toBeVisible();
  if (shots)
    await page.screenshot({
      path: resolve(live, "../../docs/images/live-reality/connecting.jpg"),
      quality: 70,
    });
  release();
  await expectOffline();
  if (shots)
    await page.screenshot({
      path: resolve(live, "../../docs/images/live-reality/offline.jpg"),
      quality: 70,
    });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect
    .poll(() => page.locator(".stage canvas").evaluate((el) => el.clientWidth))
    .toBeLessThanOrEqual(390);
  await page.getByRole("button", { name: "Reconnect" }).click();
  await expectOffline();
  await expect(page.getByRole("button", { name: "Reconnect" })).toBeVisible();
  expect(errors).toEqual([]);
});
