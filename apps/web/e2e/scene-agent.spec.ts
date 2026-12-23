import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import type { Snapshot } from "../src/scene/store";
import * as T from "three";

const live = resolve(import.meta.dirname, "../../../tools/live");
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: 1,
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
    await expect(stage).toHaveAttribute("data-agent-committed", "0");
    await expect(page.getByText("Empty", { exact: true })).toBeVisible();

    // Simulate the two model responses on the loopback stack. Use its real
    // training and held keyframes, lease, numeric gate and version transaction.
    const root = api + "/scenes/" + scene;
    const snapshot = async () => (await (await request.get(root + "/snapshot")).json()) as Snapshot;
    const photos = (s: Snapshot) =>
      s.elements.filter((e) => e.layer === "photo" && e.class === "keyframe");
    await expect
      .poll(async () => photos(await snapshot()).length, { timeout: 35000 })
      .toBeGreaterThan(1);
    const current = await snapshot();
    const frames = photos(current);
    const claim = await request.post(root + "/agent/claim", {
      data: {
        scan: current.scene.scanId,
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
      objects: [chair],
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
    await expect(stage).toHaveAttribute("data-agent-committed", "1", { timeout: 30000 });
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
    await expect(panel).toContainText("inferred");
    await expect(panel.locator("[title]").first()).toHaveAttribute("title", "agent:model:chair");
    await button("Photo").click();
    await expect(panel).toBeHidden();
    await expect(button("Agent model")).toHaveAttribute("aria-pressed", "false");
    await page.reload();
    await expect(page.getByRole("heading", { name: "Living room" })).toBeVisible();
    await button("Agent model").click();
    await expect(stage).toHaveAttribute("data-agent-committed", "1", {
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
