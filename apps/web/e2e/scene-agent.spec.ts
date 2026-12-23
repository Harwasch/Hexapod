import { test, expect } from "@playwright/test";
import { execFile, execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { promisify } from "node:util";
import * as T from "three";

const live = resolve(import.meta.dirname, "../../../tools/live");
const shots = process.env.AGENT_SHOTS === "1";
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

test("agent builds shell, furniture and small objects, then restores checked evidence", async ({
  page,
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
      const response = await route.fetch({ url: api + url.pathname.slice("/api/v1".length) });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html#" + scene);
    await expect(page.getByRole("heading", { name: "Living room" })).toBeVisible();
    const button = (name: string) => page.locator("nav").getByRole("button", { name, exact: true });
    await button("Trail").click();
    await button("Model").click();
    await expect(button("Shape")).toHaveAttribute("aria-pressed", "false");
    const stage = page.locator(".stage");
    await stage.evaluate((host) => {
      const order: string[] = [];
      new MutationObserver(() => {
        for (const key of ["shell", "big", "small", "proxies", "committed"]) {
          if (Number(host.getAttribute("data-agent-" + key)) > 0 && !order.includes(key))
            order.push(key);
        }
        host.setAttribute("data-phases", order.join(" "));
      }).observe(host, {
        attributes: true,
        attributeFilter: ["shell", "big", "small", "proxies", "committed"].map(
          (k) => "data-agent-" + k,
        ),
      });
    });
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
    await expect(stage).toHaveAttribute("data-agent-committed", String(result.committed), {
      timeout: 30000,
    });
    await expect(stage).toHaveAttribute("data-agent-proxies", "0");
    const phases = (await stage.getAttribute("data-phases"))?.split(" ") ?? [];
    expect(phases.filter((p) => ["shell", "big", "small"].includes(p))).toEqual([
      "shell",
      "big",
      "small",
    ]);
    expect(phases).toContain("proxies");
    await expect(page.getByText("Simulated")).toHaveCount(2);
    if (shots)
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
    if (shots)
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
