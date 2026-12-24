import { test, expect } from "@playwright/test";
import { execFile, execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { promisify } from "node:util";
import { mkdirSync } from "node:fs";
import type { Element, Snapshot } from "../src/scene/store";
import { hasOffice, serveOffice } from "./officeFixture";
import * as T from "three";

const live = resolve(import.meta.dirname, "../../../tools/live");
const shots = process.env.AGENT_SHOTS;
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

test("agent builds shell, furniture and small objects, then restores checked evidence", async ({
  page,
  request,
}) => {
  test.setTimeout(150000);
  const env = {
    ...process.env,
    LIVE_STATE: resolve(tmpdir(), "agent-" + randomUUID()),
    // Keep the simulated worker's raw geometry available as fixture input.
    // The viewer must still hide it until the simulated harness commits.
    SCENE_HIDE_RULES_AGENT: "false",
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
      if (/\/agent(\/enabled)?$/.test(url.pathname)) return route.fulfill({ status: 404 });
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html#" + scene);
    await expect(page.getByRole("heading", { name: "Living room" })).toBeVisible();
    const button = (name: string) => page.locator("nav").getByRole("button", { name, exact: true });
    await button("Trail").click();
    await button("Model").click();
    await expect(button("Shape")).toHaveAttribute("aria-pressed", "false");
    const stage = page.locator(".stage");
    // Collect a full camera sweep (sim.room.path) so the mesh includes both seat and back.
    const sweepSeconds = Math.ceil((2 * Math.PI) / 0.28);
    const worker = promisify(execFile)(
      resolve(live, ".venv/bin/python"),
      [
        "-m",
        "agent",
        api + "/scenes/" + scene,
        "--local",
        "--once",
        "--window",
        String(sweepSeconds),
      ],
      { cwd: live, env, timeout: 80000 },
    );
    const { stdout } = await worker;
    // The worker prints one JSON event per line (room_joined, then agent_checked).
    const lines = stdout
      .split("\n")
      .filter(Boolean)
      .map((line) => JSON.parse(line) as { event?: string; checked: number; committed: number });
    const result = lines.find((line) => line.event === "agent_checked");
    if (!result) throw Error("No agent_checked event in " + stdout);
    expect(result.committed).toBeGreaterThan(1);
    const base = api + "/scenes/" + scene;
    const { elements } = (await (await request.get(base + "/snapshot")).json()) as Snapshot;
    await expect(stage).toHaveAttribute("data-agent-empty", "true");
    await expect(stage).toHaveAttribute("data-agent-committed", "0");
    // Simulate the harness committing in stages. Keep the worker's checked
    // library refs first so picking and reload exercise the real evidence API.
    async function publish(rows: Element[], predicted = false) {
      const data = rows.map(
        ({ id, layer, pose, bounds, parts, provenance, evidenceRefs, class: kind }) => ({
          op: "upsert",
          element: {
            id,
            layer,
            pose,
            bounds,
            parts,
            class: kind,
            provenance: predicted ? "predicted" : provenance,
            evidenceRefs: [...(predicted ? [] : evidenceRefs), "agent/version/1"],
          },
        }),
      );
      expect((await request.post(base + "/versions/batch", { data })).ok()).toBeTruthy();
    }
    const rows = (name: string) => elements.filter((e) => e.layer === "agent/" + name);
    await publish(rows("shell"));
    await expect(stage).toHaveAttribute("data-agent-shell", /^[1-9]/);
    await publish(rows("big"), true);
    await expect(stage).toHaveAttribute("data-agent-proxies", /^[1-9]/);
    await expect(stage).toHaveAttribute("data-agent-big", /^[1-9]/);
    await publish([...rows("big"), ...rows("small"), ...rows("movers")]);
    await expect(stage).toHaveAttribute("data-agent-small", /^[1-9]/);
    await expect(stage).toHaveAttribute("data-agent-committed", String(result.committed), {
      timeout: 30000,
    });
    await expect(stage).toHaveAttribute("data-agent-proxies", "0");
    await expect(page.getByText("Simulated")).toHaveCount(2);
    if (shots === "1")
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/agent.jpg"),
        quality: 78,
      });
    // Project the simulated seat centre through the default stage camera.
    const camera = new T.PerspectiveCamera(44, 1126 / 764, 0.025, 150);
    camera.position.set(6.1, 6.3, 8.2);
    camera.lookAt(0, 0.9, 0);
    camera.updateMatrixWorld();
    const seat = new T.Vector3(1.55, 0.47, 0.51).project(camera);
    const pick = () =>
      stage.locator("canvas").click({ position: { x: (1 + seat.x) * 563, y: (1 - seat.y) * 382 } });
    await pick();
    const panel = page.getByRole("region", { name: "Object inspector" });
    await expect(panel).toContainText("chair");
    await expect(panel).toContainText("v1");
    await expect(panel).toContainText("inferred");
    await expect(panel).toContainText("Simulated");
    await expect(panel.getByRole("meter")).toHaveAttribute("value", /^(0\.[6-9]|1)/);
    await expect
      .poll(() =>
        panel
          .locator("img")
          .evaluateAll(
            (images) => images.filter((img) => (img as HTMLImageElement).naturalWidth > 0).length,
          ),
      )
      .toBeGreaterThan(0);
    if (shots === "1")
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/agent-chair.jpg"),
        quality: 78,
      });
    const instance = await panel.locator("[title]").first().getAttribute("title");
    await button("Real").click();
    await expect(panel).toBeHidden();
    await expect(button("Model")).toHaveAttribute("aria-pressed", "false");
    await page.reload();
    await expect(page.getByRole("heading", { name: "Living room" })).toBeVisible();
    await button("Model").click();
    await expect(stage).toHaveAttribute("data-agent-committed", String(result.committed), {
      timeout: 30000,
    });
    await pick();
    await expect(panel.locator("[title]").first()).toHaveAttribute("title", instance ?? "");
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
  const chip = page.locator("nav").getByRole("button", { name: "Model", exact: true });
  await page.goto("/scene.html#" + scene.id);
  await expect(stage).toHaveAttribute("data-mesh", /^[1-9]/, { timeout: 60000 });
  await expect(stage).toHaveAttribute("data-agent-empty", "true");
  // Dimmed while empty, and still a switch.
  await expect
    .poll(() => chip.evaluate((b) => Number(getComputedStyle(b).opacity)))
    .toBeLessThan(1);
  await chip.click();
  await expect(chip).toHaveAttribute("aria-pressed", "true");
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

test("an agent harness commit on the same layers shows", async ({ page }) => {
  test.skip(!hasOffice(), "Needs the Office prod copy");
  const { scene, elements } = await serveOffice(page);
  const keyframe = elements.find((e) => e.class === "keyframe")!;
  const desk: Element = {
    id: "agent:model:desk",
    layer: "agent/big",
    class: "desk",
    pose: [0.4, -0.2, 2.2, 0, 0, 0, 1],
    parts: [{ pose: [0.4, -0.2, 2.2, 0, 0, 0, 1], size: [1.2, 0.05, 0.6], color: 0x9a7b5c }],
    bounds: [-0.2, -0.225, 1.9, 1, -0.175, 2.5],
    provenance: "inferred",
    evidenceRefs: [keyframe.id, "agent/version/1", "judge/lpips:0.361"],
    version: 10000,
    createdAt: keyframe.createdAt,
    supersededAt: null,
  };
  elements.push(desk);
  const stage = page.locator(".stage");
  await page.goto("/scene.html#" + scene.id);
  await page.locator("nav").getByRole("button", { name: "Model", exact: true }).click();
  await expect(stage).toHaveAttribute("data-agent-empty", "false");
  await expect(stage).toHaveAttribute("data-agent-big", "1");
  await expect(stage).toHaveAttribute("data-agent-shell", "0");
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
  let conflict = "agent_lease_lost";
  await page.route("**/api/v1/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], events: [], elements: [] } });
    if (path.endsWith("/agent"))
      return route.fulfill({
        json: { agentEnabled: enabled, tasks: [], steps: [], versions: [{ n: 1 }, { n: 2 }] },
      });
    if (path.endsWith("/agent/enabled")) {
      if (missing) return route.fulfill({ status: 404 });
      if (request.method() === "PUT") {
        writes.push(request.postDataJSON());
        enabled = (request.postDataJSON() as { enabled: boolean }).enabled;
      }
      return route.fulfill({ json: { enabled } });
    }
    if (path.endsWith("/agent/tasks")) {
      if (conflict === "agent_disabled") enabled = false;
      return route.fulfill({ status: 409, json: { code: conflict } });
    }
    if (path.endsWith("/sensors")) return route.fulfill({ json: [] });
    if (path.endsWith(scene.id)) return route.fulfill({ json: scene });
    return route.fulfill({ status: 503 });
  });
  await page.goto("/scene.html#" + scene.id);
  const view = (name: string) =>
    page.locator("nav").getByRole("button", { name, exact: true }).click();
  await view("Model");
  const card = page.getByRole("region", { name: "Model agent" });
  const menu = card.getByLabel("Model menu");
  const toggle = card.getByRole("switch");
  await menu.click();
  await expect(toggle).toBeChecked();
  await toggle.click();
  await expect(card).toContainText("Off");
  await card.getByRole("button", { name: "Start" }).click();
  await expect(card).toContainText("Done");
  expect(writes).toEqual([{ enabled: false }, { enabled: true }]);

  await card.getByLabel("Nudge", { exact: true }).fill("Desk");
  await card.getByLabel("Send nudge").click();
  await expect(card.getByRole("alert")).toBeVisible();
  conflict = "agent_disabled";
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
  await response;
  await expect(card).toContainText("Off");
  await menu.click();
  await expect(toggle).toHaveCount(0);
  await expect(card.getByText("Restore v1")).toBeVisible();
});
