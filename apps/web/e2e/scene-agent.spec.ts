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
    await button("Cameras").click();
    await button("Agent model").click();
    await page.locator("summary").filter({ hasText: "Agent" }).click();
    await page.getByLabel("Nudge", { exact: true }).fill("Refine the chair");
    await page.getByRole("button", { name: "Queue nudge" }).click();
    await expect(page.getByText("Queued · 1")).toBeVisible();
    await page.locator("summary").filter({ hasText: "Agent" }).click();
    await expect(button("Mesh")).toHaveAttribute("aria-pressed", "false");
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
    const worker = promisify(execFile)(
      resolve(live, ".venv/bin/python"),
      ["-m", "sim.legacy_agent", api + "/scenes/" + scene, "--once", "--window", "10"],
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
    await button("Photo").click();
    await expect(panel).toBeHidden();
    await expect(button("Agent model")).toHaveAttribute("aria-pressed", "false");
    await page.reload();
    await expect(page.getByRole("heading", { name: "Living room" })).toBeVisible();
    await button("Agent model").click();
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
