import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { hasOffice, serveOffice } from "./officeFixture";
import type { Element, Snapshot } from "../src/scene/store";
import { pick as pickView } from "./sceneViews";

const shots = process.env.AGENT_SHOTS;
const live = resolve(import.meta.dirname, "../../../tools/live");
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

test("only a reviewed simulation commit populates the model and survives reload", async ({
  page,
  request,
}) => {
  test.setTimeout(150000);
  const env = {
    ...process.env,
    LIVE_STATE: resolve(tmpdir(), "agent-" + randomUUID()),
    API_WRITE_TOKEN: "",
    ANTHROPIC_API_KEY: "",
  };
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  try {
    const { api, scene } = JSON.parse(
      execFileSync(resolve(live, "scripts/dev-up.sh"), ["--sim", "--synthetic"], {
        env,
        encoding: "utf8",
      }),
    ) as { api: string; scene: string };
    await page.route("**/api/v1/scenes/**", async (route) => {
      const url = new URL(route.request().url());
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html#" + scene);
    await expect(page.getByRole("heading", { name: "Living room" })).toBeVisible();
    const button = (name: string) => page.locator("nav").getByRole("button", { name, exact: true });
    await pickView(page, "Trail");
    await pickView(page, "Model");
    const root = api + "/scenes/" + scene;
    await page.getByRole("button", { name: "Place menu" }).click();
    await page.getByRole("button", { name: "Model and robot" }).click();
    const card = page.getByRole("region", { name: "Model agent" });
    // A place starts with the agent off, and a nudge queues without turning it on.
    await expect(card.getByRole("button", { name: "Build" })).toBeVisible();
    await expect(card).toContainText("Off");
    expect(await (await request.get(root + "/agent/enabled")).json()).toMatchObject({
      enabled: false,
    });
    await page.getByLabel("Nudge", { exact: true }).fill("Refine the chair");
    await page.getByRole("button", { name: "Send nudge" }).click();
    await expect(card.getByText("Queued · 1")).toBeVisible();
    await card.getByRole("button", { name: "Build" }).click();
    await expect(card).toContainText("Idle");
    await expect(page.locator(".room")).toHaveAttribute("data-sim", "true");
    const stage = page.locator(".stage");
    await expect(stage).toHaveAttribute("data-agent-committed", "0");
    await expect(stage).toHaveAttribute("data-agent-empty", "true");

    // Simulate the two model responses on the loopback stack. Use its real
    // training and held keyframes, lease, numeric gate and version transaction.
    const snapshot = async () => (await (await request.get(root + "/snapshot")).json()) as Snapshot;
    const photos = (s: Snapshot) =>
      s.elements.filter((e) => e.layer === "photo" && e.class === "keyframe");
    await expect
      .poll(async () => photos(await snapshot()).length, { timeout: 35000 })
      .toBeGreaterThan(1);
    const current = await snapshot();
    const frames = photos(current);
    const { tasks } = (await (await request.get(root + "/agent")).json()) as {
      tasks: { id: string }[];
    };
    const claim = await request.post(root + "/agent/claim", {
      data: {
        scan: current.scene.scanId,
        task: tasks[0]!.id,
        region: "0,0",
        fingerprint: "simulated",
      },
    });
    expect(claim.ok()).toBe(true);
    const { lease } = (await claim.json()) as { lease: { id: string } };
    const chair = {
      key: "chair",
      name: "chair",
      stage: "big",
      parts: [{ pose: [1.55, 0.47, 0.51, 0, 0, 0, 1], size: [0.96, 0.94, 0.92], color: 0x6392af }],
      bounds: [1.07, 0, 0.05, 2.03, 0.94, 0.97],
    };
    const wall = {
      key: "wall",
      name: "wall",
      stage: "shell",
      parts: [{ pose: [0, 1.45, -2.8, 0, 0, 0, 1], size: [7, 2.9, 0.08], color: 0xe2dace }],
      bounds: [-3.5, 0, -2.84, 3.5, 2.9, -2.76],
    };
    const book = {
      key: "book",
      name: "book",
      stage: "small",
      parts: [
        { pose: [-0.99, 0.57, -0.04, 0, 0, 0, 1], size: [0.43, 0.06, 0.31], color: 0x253044 },
      ],
      bounds: [-1.205, 0.54, -0.195, -0.775, 0.6, 0.115],
    };
    const before = { psnr: 12, lpips: 0.5, depthMm: 300 };
    const score = { psnr: 15, lpips: 0.4, depthMm: 200 };
    const draft = {
      lease: lease.id,
      parent: 0,
      author: "opus",
      reviewer: "astra",
      approved: true,
      evidence: [frames[0]!.id],
      held: [frames[1]!.id],
      before,
      score,
      samples: [{ ref: frames[1]!.id, before, repeat: before, score }],
      objects: [wall, chair, book],
      source: "{}",
    };
    const versions = root + "/agent/versions";
    expect((await request.post(versions, { data: { ...draft, approved: false } })).status()).toBe(
      409,
    );
    expect((await snapshot()).elements.some((e) => e.layer.startsWith("agent/"))).toBe(false);
    const published = await request.post(versions, { data: draft });
    expect(published.ok()).toBe(true);
    expect(await published.json()).toMatchObject({
      version: { comparison: { psnr: { verdict: "gain" } } },
    });
    expect(
      (
        await request.post(root + "/agent/steps", { data: { lease: lease.id, action: "done" } })
      ).ok(),
    ).toBe(true);
    await expect(stage).toHaveAttribute("data-agent-committed", "3", { timeout: 30000 });
    await expect(card).toContainText("Done");
    await expect(card).toContainText("12 → 15");
    for (const layer of ["shell", "big", "small"])
      await expect(stage).toHaveAttribute("data-agent-" + layer, "1");
    await expect(page.getByText("Simulated", { exact: true }).first()).toBeVisible();
    // Framing depends on the scan. Project through the active camera, then make
    // a real pointer pick through the canvas, including after the reload.
    const pick = async () => {
      const canvas = stage.locator("canvas");
      const position = await canvas.evaluate(
        (element, point) => {
          const { sceneBench } = window as unknown as {
            sceneBench: { project: (point: number[]) => [number, number, number] };
          };
          const [x, y] = sceneBench.project(point);
          const { width, height } = element.getBoundingClientRect();
          return { x: ((1 + x) * width) / 2, y: ((1 - y) * height) / 2 };
        },
        chair.parts[0]!.pose.slice(0, 3),
      );
      await test.step(`Pick chair at ${JSON.stringify(position)}`, () =>
        canvas.click({ position }));
    };
    await pick();
    const panel = page.getByRole("region", { name: "Object inspector" });
    await expect(panel).toContainText("chair");
    await expect(panel).toContainText("inferred");
    await expect(panel.locator("[title]").first()).toHaveAttribute("title", "agent:model:chair");
    await page.getByRole("button", { name: "Close panel" }).click();
    await button("Return to place").click();
    await expect(panel).toBeHidden();
    await expect(page.locator(".room")).toHaveAttribute("data-sim", "false");
    await page.reload();
    await expect(page.getByRole("heading", { name: "Living room" })).toBeVisible();
    await button("Simulate").click();
    await expect(stage).toHaveAttribute("data-agent-committed", "3", {
      timeout: 30000,
    });
    await pick();
    await expect(panel.locator("[title]").first()).toHaveAttribute("title", "agent:model:chair");
    expect(errors).toEqual([]);
  } finally {
    await page.close();
    execFileSync(resolve(live, "scripts/dev-down.sh"), [], { env });
  }
});

// The Office place's head holds 20 rules-based shapes from the retired agent worker.
// Served as stored (the API would already drop them), the viewer still hides them.
test("the Agent model layer is empty until an agent model commits", async ({ page }) => {
  test.skip(!hasOffice(), "Needs the Office prod copy");
  test.setTimeout(90000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { scene, elements } = await serveOffice(page);
  expect(elements.filter((e) => e.layer.startsWith("agent/")).length).toBeGreaterThanOrEqual(20);
  const stage = page.locator(".stage");
  const chip = page.locator("nav").getByRole("button", { name: "Simulate", exact: true });
  await page.goto("/scene.html#" + scene.id);
  await expect(stage).toHaveAttribute("data-mesh", /^[1-9]/, { timeout: 60000 });
  await expect(stage).toHaveAttribute("data-agent-empty", "true");
  // Readable while empty, and still a switch.
  await chip.click();
  await expect(page.locator(".room")).toHaveAttribute("data-sim", "true");
  await expect(page.locator(".sim-label")).toHaveCSS("opacity", "1");
  for (const stageName of ["shell", "big", "small"])
    await expect(stage).toHaveAttribute("data-agent-" + stageName, "0");
  await expect(page.locator(".agent-key, .agent-card")).toHaveCount(0);
  if (shots && shots !== "1") {
    mkdirSync(shots, { recursive: true });
    await page.waitForTimeout(1500);
    await page.screenshot({ path: resolve(shots, "agent-empty.png") });
  }
  expect(errors).toEqual([]);
});

test("a paired browser sees a harness commit without operator controls", async ({ page }) => {
  test.skip(!hasOffice(), "Needs the Office prod copy");
  const { scene, elements } = await serveOffice(page);
  const agentRequests: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/scenes/" + scene.id + "/agent")) agentRequests.push(request.url());
  });
  await page.addInitScript((writeToken) => {
    localStorage.setItem("twin.settings.v1", JSON.stringify({ state: { writeToken }, version: 3 }));
  }, "hex_browser_" + randomUUID());
  const keyframe = elements.find((e) => e.class === "keyframe")!;
  const desk: Element = {
    id: "agent:model:desk",
    layer: "agent/big",
    class: "desk",
    pose: [0.4, -0.2, 2.2, 0, 0, 0, 1],
    parts: [{ pose: [0.4, -0.2, 2.2, 0, 0, 0, 1], size: [1.2, 0.05, 0.6], color: 0x9a7b5c }],
    bounds: [-0.2, -0.225, 1.9, 1, -0.175, 2.5],
    provenance: "inferred",
    evidenceRefs: [keyframe.id],
    version: 10000,
    createdAt: keyframe.createdAt,
    supersededAt: null,
  };
  elements.push(desk);
  const stage = page.locator(".stage");
  await page.goto("/scene.html#" + scene.id);
  await page.locator("nav").getByRole("button", { name: "Simulate", exact: true }).click();
  await expect(stage).toHaveAttribute("data-agent-empty", "false");
  await expect(stage).toHaveAttribute("data-agent-big", "1");
  await expect(stage).toHaveAttribute("data-agent-shell", "0");
  await expect(page.getByRole("region", { name: "Model agent" })).toHaveCount(0);
  expect(agentRequests).toEqual([]);
});

test("Model follows the place switch, including a concurrent disable and a missing endpoint", async ({
  page,
}) => {
  const scene = {
    id: randomUUID(),
    name: "Studio",
    version: 1,
    createdAt: new Date().toISOString(),
  };
  const writes: unknown[] = [];
  let enabled = true;
  let missing = false;
  const tasks: { id: string; text: string; due: string }[] = [];
  let full = true;
  const status = () => ({
    agentEnabled: enabled,
    tasks,
    steps: [],
    versions: [],
    lease: null,
    completed: {},
    reservedCents: {},
    retryAt: null,
  });
  await page.route("**/api/v1/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], events: [], elements: [] } });
    // This test exercises the Simulator card on a place without hosted run options.
    if (path.endsWith("/agent/options")) return route.fulfill({ json: { options: [] } });
    if (path.endsWith("/agent")) return route.fulfill({ json: status() });
    if (path.endsWith("/agent/enabled")) {
      if (missing) return route.fulfill({ status: 404 });
      if (request.method() === "PUT") {
        writes.push(request.postDataJSON());
        enabled = (request.postDataJSON() as { enabled: boolean }).enabled;
      }
      return route.fulfill({ json: { enabled } });
    }
    if (path.endsWith("/agent/tasks")) {
      if (full)
        return route.fulfill({
          status: 409,
          json: { status: 409, title: "Conflict", detail: "Task queue full" },
        });
      // Another operator paused the place. Nudges still queue while it is off.
      enabled = false;
      tasks.push({ id: randomUUID(), text: "Desk", due: new Date().toISOString() });
      return route.fulfill({ json: status() });
    }
    if (path.endsWith("/sensors")) return route.fulfill({ json: [] });
    if (path.endsWith(scene.id)) return route.fulfill({ json: scene });
    return route.fulfill({ status: 503 });
  });
  await page.goto("/scene.html#" + scene.id);
  const view = (name: string) => pickView(page, name);
  await view("Model");
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Model and robot" }).click();
  const card = page.getByRole("region", { name: "Model agent" });
  const menu = card.getByLabel("Model menu");
  const toggle = card.getByRole("switch");
  await menu.click();
  await expect(toggle).toBeChecked();
  await toggle.click();
  await expect(card).toContainText("Off");
  await card.getByRole("button", { name: "Build" }).click();
  await expect(card).toContainText("Idle");
  expect(writes).toEqual([
    { enabled: false, source: "web" },
    { enabled: true, source: "simulator" },
  ]);

  await card.getByLabel("Nudge", { exact: true }).fill("Desk");
  await card.getByLabel("Send nudge").click();
  await expect(card.getByRole("alert")).toBeVisible();
  await expect(card).toContainText("Idle");
  full = false;
  await card.getByLabel("Send nudge").click();
  await expect(card).toContainText("Off");
  await expect(card.getByRole("alert")).toHaveCount(0);
  await menu.click();
  await expect(toggle).not.toBeChecked();

  await view("Real");
  missing = true;
  const response = page.waitForResponse(
    (r) => r.url().endsWith("/agent/enabled") && r.status() === 404,
  );
  await view("Model");
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Model and robot" }).click();
  await response;
  await expect(card).toContainText("Off");
  await expect(menu).toHaveCount(0);
  await expect(card.getByRole("button", { name: /Start|Build/ })).toHaveCount(0);
});
