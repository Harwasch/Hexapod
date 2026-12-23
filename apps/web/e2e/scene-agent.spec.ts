import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import type { Element } from "../src/scene/store";
import { hasOffice, serveOffice } from "./officeFixture";

const shots = process.env.AGENT_SHOTS;
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: shots ? 2 : 1 });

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
  const chip = page.locator("nav").getByRole("button", { name: "Agent model", exact: true });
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
  if (shots) {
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
  await page.locator("nav").getByRole("button", { name: "Agent model", exact: true }).click();
  await expect(stage).toHaveAttribute("data-agent-empty", "false");
  await expect(stage).toHaveAttribute("data-agent-big", "1");
  await expect(stage).toHaveAttribute("data-agent-shell", "0");
});
