import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";

/**
 * Scan and Simulator, and Simulator's sandbox edits (Dec 27 2026): select an object, drag it,
 * turn it, hide it, then Save sends one batch; Undo walks local steps first. Mocked API only,
 * so it runs in every browser project.
 */
const scene = {
  id: randomUUID(),
  name: "Living room",
  version: 2,
  createdAt: new Date().toISOString(),
};
const chair = {
  id: "agent:model:chair",
  layer: "agent/big",
  class: "chair",
  pose: [0, 0.9, 0, 0, 0, 0, 1],
  bounds: [-0.6, 0.3, -0.6, 0.6, 1.5, 0.6],
  parts: [{ pose: [0, 0.9, 0, 0, 0, 0, 1], size: [1.6, 1.2, 1.6], color: 0xc07050 }],
  provenance: "inferred",
  evidenceRefs: ["kf:1"],
  version: 2,
  createdAt: new Date(0).toISOString(),
  supersededAt: null,
};

async function serve(page: Page) {
  const edits: unknown[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], elements: [chair], events: [] } });
    if (path.endsWith("/agent"))
      return route.fulfill({
        json: { versions: [{ version: 1 }, { version: 2 }], tasks: [], steps: [] },
      });
    if (path.endsWith("/edits")) {
      edits.push(route.request().postDataJSON());
      return route.fulfill({ json: { version: { version: 3 }, revisions: [] } });
    }
    if (path.endsWith("/token")) return route.fulfill({ status: 503, json: {} });
    if (path.endsWith(scene.id)) return route.fulfill({ json: scene });
    return route.fulfill({ json: [] });
  });
  return edits;
}

test("two views; Simulator edits stay local until Save", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const edits = await serve(page);
  await page.goto("/scene.html#" + scene.id);
  const nav = page.locator("nav[aria-label=View]");
  await expect(nav.getByRole("button", { name: "Simulate" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Scan", exact: true })).toBeVisible();
  await expect(page.locator(".stage")).toHaveAttribute("data-photo-visible", "true");
  for (const gone of ["Real", "Shape", "Model", "Trail", "Live"])
    await expect(nav.getByRole("button", { name: gone, exact: true })).toHaveCount(0);

  const stage = page.locator(".stage");
  await nav.getByRole("button", { name: "Simulate" }).click();
  await expect(stage).toHaveAttribute("data-agent-model-visible", "true");
  await expect(stage).toHaveAttribute("data-photo-visible", "false");
  await expect(stage).toHaveAttribute("data-agent-committed", "1");

  const box = (await stage.locator("canvas").boundingBox())!;
  const cx = box.x + box.width / 2,
    cy = box.y + box.height / 2;
  await page.mouse.click(cx, cy);
  const inspector = page.getByRole("region", { name: "Object inspector" });
  await expect(inspector).toContainText("chair");

  // Drag the selected chair: it moves, nothing is sent.
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  await page.mouse.move(cx + 120, cy, { steps: 8 });
  await page.mouse.up();
  await expect(stage).toHaveAttribute("data-sim-unsaved", "1");
  await inspector.getByRole("button", { name: "Turn right" }).click();
  expect(edits).toHaveLength(0);

  // Undo the turn, then save the move.
  await page.keyboard.press("Control+z");
  const changes = page.getByRole("toolbar", { name: "Changes" });
  await changes.getByRole("button", { name: "Save" }).click();
  await expect.poll(() => edits.length).toBe(1);
  const sent = (edits[0] as { edits: { id: string; pose: number[] }[] }).edits;
  expect(sent).toHaveLength(1);
  expect(sent[0]!.id).toBe("chair");
  expect(sent[0]!.pose[0]).toBeGreaterThan(0.1);
  // Turn undone: no rotation was saved.
  expect(sent[0]!.pose.slice(3)).toEqual([0, 0, 0, 1]);
  await expect(changes).toHaveCount(0);

  // Hide, then show it again from the hidden list; Discard drops the pair.
  await page.mouse.click(cx + 120 * 0.9, cy);
  await expect(inspector).toBeVisible();
  await page.keyboard.press("h");
  await expect(stage).toHaveAttribute("data-sim-hidden", "1");
  await page.locator(".sim-hidden summary").click();
  await page.getByRole("button", { name: "Show chair" }).click();
  await expect(stage).toHaveAttribute("data-sim-hidden", "0");
  await changes.getByRole("button", { name: "Discard changes" }).click();
  await expect(stage).toHaveAttribute("data-sim-unsaved", "0");
  expect(edits).toHaveLength(1);

  await nav.getByRole("button", { name: "Return to place" }).click();
  await expect(stage).toHaveAttribute("data-photo-visible", "true");
  await expect(inspector).toBeHidden();
  expect(errors).toEqual([]);
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 393, height: 659 }, hasTouch: true });

  test("a finger selects and drags the object under the Connecting spinner", async ({
    page,
    browserName,
  }) => {
    test.skip(browserName !== "chromium", "Touch moves are sent through Chromium's protocol");
    await serve(page);
    await page.goto("/scene.html#" + scene.id);
    const stage = page.locator(".stage");
    await page.locator("nav[aria-label=View]").getByRole("button", { name: "Simulate" }).click();
    await expect(stage).toHaveAttribute("data-agent-committed", "1");
    await expect(page.getByRole("status", { name: "Connecting" })).toBeVisible();

    const box = (await stage.locator("canvas").boundingBox())!;
    const x = box.x + box.width / 2,
      y = box.y + box.height / 2;
    const cdp = await page.context().newCDPSession(page);
    const touch = async (dx: number) => {
      const at = (d: number) => [{ x: x + d, y }];
      await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: at(0) });
      for (const part of [0.25, 0.5, 0.75, 1])
        await cdp.send("Input.dispatchTouchEvent", {
          type: "touchMove",
          touchPoints: at(dx * part),
        });
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    };

    // A real finger wobbles: that is still a tap, and it moves nothing.
    await touch(8);
    await expect(page.getByRole("region", { name: "Object inspector" })).toContainText("chair");
    await touch(8);
    await expect(stage).toHaveAttribute("data-sim-unsaved", "0");
    await touch(60);
    await expect(stage).toHaveAttribute("data-sim-unsaved", "1");

    // Every control on the small stage can be reached: nothing covers the hidden list.
    const undo = (await page.getByRole("button", { name: "Undo", exact: true }).boundingBox())!;
    const back = (await page.getByRole("button", { name: "Return to place" }).boundingBox())!;
    expect(undo.y + undo.height).toBeLessThanOrEqual(back.y);
    // Chromium drops a tap that lands within moments of a drag, faster than any finger.
    const list = page.locator(".sim-hidden summary");
    await expect(async () => {
      await page.getByRole("button", { name: "Hide", exact: true }).tap({ timeout: 1000 });
      await expect(list).toBeVisible({ timeout: 1000 });
    }).toPass();
    await list.tap();
    await page.getByRole("button", { name: "Show chair" }).tap();
    await expect(stage).toHaveAttribute("data-sim-hidden", "0");
  });
});
