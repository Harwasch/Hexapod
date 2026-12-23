import { captureUX } from "./sceneShots";
import type { components } from "@twin/contracts";
import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { tmpdir } from "node:os";
import { randomUUID } from "node:crypto";

const live = resolve(import.meta.dirname, "../../../tools/live");
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, trace: "off" });

test("Stop offers an independent quality decision while the calibrated room stays live", async ({
  page,
  request,
}) => {
  test.setTimeout(120000);
  const env = { ...process.env, LIVE_STATE: resolve(tmpdir(), "observe-" + randomUUID()) };
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  try {
    const { api, scene } = JSON.parse(
      execFileSync(resolve(live, "scripts/dev-up.sh"), ["--sim", "--synthetic"], {
        env,
        encoding: "utf8",
      }),
    ) as { api: string; scene: string };
    const path = api + "/scenes/" + scene;
    await page.route("**/api/v1/scenes/**", async (route) => {
      const url = new URL(route.request().url());
      await route.fulfill({
        response: await route.fetch({ url: api + url.pathname.slice("/api/v1".length) }),
      });
    });
    await page.goto("/scene.html#" + scene);
    const stage = page.locator(".stage");
    const phone = page.locator('[data-sensor="iPhone"]');
    await expect(phone).toHaveAttribute("data-level", "Scan", { timeout: 30000 });
    await expect(stage).toHaveAttribute("data-cameras", "2", { timeout: 30000 });
    await expect(page.locator('[data-registration="registered"]')).toHaveText(
      /registered\s*\d+\.\d{2} px/i,
      { timeout: 30000 },
    );
    await expect(page.getByRole("heading", { name: "Quality" })).toHaveCount(0);
    await expect
      .poll(async () => Number(await stage.getAttribute("data-mesh")))
      .toBeGreaterThan(65);
    const initial = (await (await request.get(path)).json()) as { scanId: string };
    expect(
      (await request.post(api + "/scenes/phone/" + initial.scanId + "/stop")).ok(),
    ).toBeTruthy();
    const quality = page.getByRole("region", { name: "Improve scan" });
    await expect(quality.getByRole("button", { name: /Make it better.*1–12/ })).toBeVisible();
    await expect(phone).toHaveAttribute("data-level", "Watch");
    await expect
      .poll(() =>
        phone.locator("video").evaluate((video) => (video as HTMLVideoElement).readyState),
      )
      .toBeGreaterThanOrEqual(2);
    await captureUX(page, "after-stop");
    const menu = page.getByRole("button", { name: "Place menu" });
    await menu.click();
    const improve = page.getByRole("switch", { name: "Keep improving" });
    await expect(improve).not.toBeChecked();
    await improve.click();
    await expect(improve).toBeChecked();
    expect(await (await request.get(path)).json()).toMatchObject({
      keepImproving: true,
      quality: null,
      buildJobId: null,
    });
    await menu.click();
    await quality.getByRole("button", { name: /Make it better/ }).click();
    await expect(quality.getByRole("button", { name: /Max.*4–12/ })).toBeVisible();
    expect(await (await request.get(path)).json()).toMatchObject({
      quality: null,
      buildJobId: null,
    });
    await page.mouse.move(900, 440);
    if (process.env.OBSERVE_SHOTS === "1")
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/quality.jpg"),
        quality: 80,
      });
    await quality.getByRole("button", { name: /High.*1–4/ }).click();
    await expect(quality).toBeHidden();
    await menu.click();
    expect(await (await request.get(path)).json()).toMatchObject({
      quality: "high",
      keepImproving: true,
      buildJobId: null,
    });
    await improve.click();
    await expect(improve).not.toBeChecked();
    expect(await (await request.get(path)).json()).toMatchObject({
      quality: "high",
      keepImproving: false,
    });
    await expect(stage).toHaveAttribute("data-cameras", "2");
    if (process.env.OBSERVE_SHOTS === "1")
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/observe.jpg"),
        quality: 78,
      });
    const list = (await (
      await request.get(path + "/sensors")
    ).json()) as components["schemas"]["SensorRead"][];
    const tapo = list.find((s) => s.kind === "tapo");
    if (!tapo?.calibration) throw Error("Missing calibration");
    const { intrinsics, pose, method, quality: score } = tapo.calibration;
    const check = await request.put(path + "/sensors/" + tapo.id + "/calibration", {
      data: { intrinsics, pose, method, quality: score, registration: "drift", residualPx: 1.25 },
    });
    expect(check.ok()).toBeTruthy();
    await expect(page.locator('[data-registration="drift"]')).toHaveText(/drift\s*1.25 px/i);
    await expect(stage).toHaveAttribute("data-cameras", "1");
    expect(errors).toEqual([]);
  } finally {
    await page.close();
    execFileSync(resolve(live, "scripts/dev-down.sh"), [], { env });
  }
});
