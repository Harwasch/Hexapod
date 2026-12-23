import { captureUX } from "./sceneShots";
import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import type { Snapshot } from "../src/scene/store";
import { trackRoomRetries } from "./sceneOffline";

const live = resolve(import.meta.dirname, "../../../tools/live");
const shots = process.env.PRODUCT_SHOTS === "1";
const movie = process.env.PRODUCT_MOVIE;
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

test("scan, choose High, observe a local rebuild and replay the scan", async ({
  page,
  request,
}) => {
  test.setTimeout(150000);
  const state = resolve(tmpdir(), "product-" + randomUUID());
  const env = { ...process.env, LIVE_STATE: state };
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  const stage = page.locator(".stage");
  const layer = (name: string) => page.locator("nav").getByRole("button", { name, exact: true });
  const shot = async (name: string) => {
    if (movie && ["quality", "reality-live", "reality", "history-scan", "objects"].includes(name))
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
    await page.route(/\/api\/v1\/(?:scenes\/|live\/wake$)/, async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/agent"))
        return route.fulfill({ json: { tasks: [], steps: [], versions: [] } });
      if (url.pathname.endsWith("/agent/enabled"))
        return route.fulfill({ json: { enabled: true } });
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      if (empty && url.pathname.endsWith("/snapshot")) {
        const data = (await response.json()) as Snapshot;
        return route.fulfill({ response, json: { ...data, sensors: [] } });
      }
      if (empty && url.pathname.endsWith("/sensors")) return route.fulfill({ response, json: [] });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html#" + scene);
    await expect(page.getByRole("slider", { name: "Time" })).toBeVisible();
    if (empty) {
      await expect(page.getByText("No sensors")).toBeVisible();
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
    await expect(stage.locator("canvas")).toHaveAttribute("data-splats", /^[1-9]/, {
      timeout: 30000,
    });
    await shot("buildup");
    await captureUX(page, "live-place");
    const detail = page.getByRole("button", { name: "Sensor details" }).first();
    await detail.click();
    await captureUX(page, "sensor-detail");
    await detail.click();
    await page.getByRole("button", { name: "Device" }).click();
    await captureUX(page, "add-device");
    await page.getByRole("button", { name: "Close" }).click();
    const scanTime = Date.now();
    if (movie) {
      await page.mouse.move(485, 420);
      await page.mouse.down();
      await page.mouse.move(548, 448, { steps: 18 });
      await page.mouse.up();
      await page.getByRole("button", { name: "Reset camera" }).click();
    }
    await expect
      .poll(async () => (await snapshot()).elements.some((e) => e.layer === "agent/shell"), {
        intervals: [250],
        timeout: 35000,
      })
      .toBe(true);
    await layer("Model").click();
    await expect(stage).toHaveAttribute("data-agent-shell", /^[1-9]/, { timeout: 35000 });
    await shot("shell");
    await expect(stage).toHaveAttribute("data-agent-big", /^[1-9]/);
    await shot("furniture");
    await expect(stage).toHaveAttribute("data-agent-small", /^[1-9]/);
    await expect(stage).toHaveAttribute("data-agent-committed", /^[1-9]/);
    await shot("objects");
    await layer("Real").click();
    const quality = page.getByRole("region", { name: "Improve scan" });
    await expect(quality).toBeVisible();
    const menu = page.getByRole("button", { name: "Place menu" });
    await menu.click();
    await page.getByRole("switch", { name: "Keep improving" }).click();
    await menu.click();
    await quality.getByRole("button", { name: /Make it better/ }).click();
    await shot("quality");
    if (!movie) {
      // A malformed grant or response must keep the chosen settings available.
      let fail!: () => void;
      const interrupted = new Promise<void>((resolve) => {
        fail = resolve;
      });
      await page.route(
        "**/scenes/*/build",
        async (route) => {
          await interrupted;
          await route.fulfill({ body: "", status: 200 });
        },
        { times: 1 },
      );
      await quality.getByRole("button", { name: /High/ }).click();
      await expect(quality.getByText("Building…")).toBeDisabled();
      await shot("building");
      fail();
      await expect(quality.getByRole("alert")).toHaveText("Retry");
      await expect(quality.getByRole("button", { name: /High/ })).toBeEnabled();
      await shot("retry");
    }
    const before = await snapshot();
    await layer("Shape").click();
    await quality.getByRole("button", { name: /Make it better/ }).click();
    await quality.getByRole("button", { name: /High/ }).click();
    await expect(quality).toBeHidden();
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
    await expect(page.getByText("chair moved", { exact: true })).toBeVisible();
    await shot("reality-live");
    const changed = async () =>
      (await snapshot()).elements.filter(
        (e) => e.class === "spz" && e.evidenceRefs.some((r) => r.startsWith("change:")),
      );
    await expect.poll(async () => (await changed()).length).toBeGreaterThan(0);
    const after = await snapshot();
    expect(after.scene).toMatchObject({ quality: "high", keepImproving: true, buildJobId: null });
    const chair = before.elements.find((e) => e.class === "chair" && e.layer === "agent/big");
    expect(chair).toBeDefined();
    const moved = after.elements.find((e) => e.id === chair?.id);
    expect(moved?.pose).not.toEqual(chair?.pose);
    expect(moved?.evidenceRefs[0]).toBe(chair?.evidenceRefs[0]);
    for (const tile of await changed()) {
      const old = before.elements.find((e) => e.id === tile.id);
      expect(old).toBeDefined();
      expect(tile.version).toBeGreaterThan(old?.version ?? 0);
      expect((await request.get(path + "/previews/" + String(tile.version))).ok()).toBeTruthy();
    }
    await page.getByRole("button", { name: "Jump to entered" }).first().click();
    await expect(stage).toHaveAttribute("data-moved", "0");
    await expect(stage).toHaveAttribute("data-movers", /person/);
    await shot("reality");
    await page.getByRole("slider", { name: "Time" }).fill(String(scanTime));
    await expect(stage).toHaveAttribute("data-at", String(scanTime));
    await expect(stage).toHaveAttribute("data-movers", "");
    await expect(stage).toHaveAttribute("data-tiles", "0");
    await expect(stage).toHaveAttribute("data-cameras", "1");
    await layer("Real").click();
    await expect(stage.locator("canvas")).toHaveAttribute("data-splats", /^[1-9]/);
    await shot("history-scan");
    await page.getByRole("button", { name: "Now", exact: true }).click();
    await expect(stage).toHaveAttribute("data-moved", "1");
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
  await expect(page.getByText("Connecting", { exact: true })).toBeVisible();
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
