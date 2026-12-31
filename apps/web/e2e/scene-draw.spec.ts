import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import type { components } from "@twin/contracts";
import { place, progress } from "./clarityFixture";

type Job = components["schemas"]["DrawJob"];
type Request = components["schemas"]["DrawRequest"];

// Two synthetic pictures with the same grid so a misplaced wipe is visible.
async function image(page: Page, wall: string) {
  const data = await page.evaluate((color) => {
    const canvas = document.createElement("canvas");
    canvas.width = 1280;
    canvas.height = 720;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = color;
    ctx.fillRect(0, 0, 1280, 720);
    ctx.fillStyle = "#625147";
    ctx.fillRect(0, 480, 1280, 240);
    ctx.fillStyle = "#b2d8eb";
    ctx.fillRect(440, 60, 400, 280);
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 10;
    ctx.strokeRect(440, 60, 400, 280);
    ctx.fillStyle = "#ddd";
    ctx.fillRect(635, 60, 10, 280);
    ctx.fillStyle = "#1c2e43";
    ctx.fillRect(260, 380, 760, 28);
    ctx.fillRect(280, 408, 20, 160);
    ctx.fillRect(980, 408, 20, 160);
    return canvas.toDataURL().split(",")[1]!;
  }, wall);
  return Buffer.from(data, "base64");
}

test.use({ hasTouch: true, trace: "off" });
for (const [width, height] of [
  [390, 844],
  [820, 1106],
  [1440, 900],
] as const) {
  test(`Draw this view at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    const { state, sensor, iso, now } = await place(page, { stopped: true });
    state.progress = progress("ready");
    const base = "/api/v1/scenes/" + state.scene.id + "/draw";
    const picture = await image(page, "#978576");
    const photo = await image(page, "#557276");
    const jobs: Job[] = [];
    const requests: Request[] = [];
    let finish = false;
    await page.route(new RegExp(base + "(?:[/?]|$)"), (route) => {
      const req = route.request();
      expect(req.headers().authorization).toBeTruthy();
      const path = new URL(req.url()).pathname.slice(base.length);
      if (path === "/status")
        return route.fulfill({
          json: {
            enabled: true,
            models: ["atlas", "worldverse"],
            sensors: [sensor],
            requestLimitUsd: 1,
            remainingUsd: 5,
            remainingByModelUsd: { atlas: 5, worldverse: 5 },
            pictureUsd: { atlas: 0.04, worldverse: 1 },
            dailyLimitUsd: 5,
            resetsAt: iso(now + 60000),
          },
        });
      if (path === "/jobs") return route.fulfill({ json: jobs });
      if (!path) {
        const body = req.postDataJSON() as Request;
        requests.push(body);
        const job: Job = {
          id: randomUUID(),
          model: body.model,
          automatic: body.automatic,
          hiddenSensorId: body.hiddenSensorId ?? null,
          camera: body.hiddenSensorId
            ? { ...body.camera, pose: [1, 1, 2, 0, 0, 0, 1], cx: 612, fy: 830, fx: 850 }
            : body.camera,
          stage: "drawing",
          status: "drawing",
          score: null,
          instant: now,
          createdAt: iso(now),
          startedAt: iso(now),
          deadline: iso(now + 600000),
          finishedAt: null,
          reservedUsd: 1,
          costUsd: null,
          seconds: null,
          modelVersion: null,
          errorCode: null,
          skipped: [],
          context: {
            slots: 128,
            live: 1,
            scan: 1,
            photos: [
              { source: "scan", sensorId: randomUUID(), revision: 1 },
              { source: "live", sensorId: randomUUID(), offsetMs: -12 },
            ],
          },
          pictureUrl: null,
          realPhotoUrl: null,
          realPhotoOffsetMs: null,
        };
        jobs.unshift(job);
        return route.fulfill({ status: 202, json: job });
      }
      const job = jobs.find((j) => path.startsWith("/jobs/" + j.id))!;
      if (path.endsWith("/picture") || path.endsWith("/real-photo"))
        return route.fulfill({
          contentType: "image/png",
          body: path.endsWith("/picture") ? picture : photo,
        });
      if (path.endsWith("/score")) {
        expect(req.method()).toBe("PUT");
        job.score = (req.postDataJSON() as components["schemas"]["DrawScore"]).score;
      } else if (finish) {
        job.status = job.stage = "done";
        job.pictureUrl = base + "/jobs/" + job.id + "/picture";
        if (job.hiddenSensorId) job.realPhotoUrl = base + "/jobs/" + job.id + "/real-photo";
      }
      return route.fulfill({ json: job });
    });
    const button = (name: string) => page.getByRole("button", { name, exact: true });
    const shot = async (name: string) => {
      const bar = (await page.locator(".draw-bar").boundingBox())!;
      expect(bar.x).toBeGreaterThanOrEqual(0);
      expect(bar.x + bar.width).toBeLessThanOrEqual(width);
      for (const selector of [
        ".stage",
        ".reset",
        ".cutaway",
        ".scan-status",
        ".after-stop",
        ".line-dock",
      ]) {
        const box = (await page.locator(selector).boundingBox())!;
        expect(box.y).toBeGreaterThanOrEqual(bar.y + bar.height);
      }
      if (["result", "history", "hidden-camera", "auto"].includes(name)) {
        const context = page.getByRole("img", { name: /1 live, 1 scan, 126 empty/ });
        await expect(context).toBeVisible();
        const rect = (await context.boundingBox())!;
        expect(rect.width).toBeGreaterThanOrEqual(256);
        expect(rect.y).toBeGreaterThanOrEqual(bar.y + bar.height);
        for (const selector of [".scan-status", ".after-stop"]) {
          const control = (await page.locator(selector).boundingBox())!;
          expect(rect.y + rect.height).toBeLessThanOrEqual(control.y);
        }
      }
      await page.screenshot({ path: `test-results/draw-view/${width}-${name}.png` });
    };
    await page.goto("/scene.html#" + state.scene.id);
    await expect(button("Draw this view")).toBeVisible();
    await expect(button("Higher quality")).toBeVisible();
    await expect(page.locator(".scan-status")).toBeVisible();
    await expect(page.locator(".line-dock")).toBeVisible();
    await shot("idle");
    await button("Draw this view").click();
    await expect(page.getByText("Drawing", { exact: true })).toBeVisible();
    await expect(page.locator(".stage canvas")).toHaveAttribute("inert", "");
    await shot("drawing");
    await page.reload();
    await expect(page.getByText("Drawing", { exact: true })).toBeVisible();
    expect(requests).toHaveLength(1);
    expect(requests[0]?.camera).toMatchObject({ width: 1280, height: 720, cx: 640, cy: 360 });
    finish = true;
    const wipe = page.getByRole("slider", { name: "3D scan / Atlas" });
    await expect(wipe).toBeVisible();
    await shot("result");
    await wipe.press("ArrowRight");
    await expect(wipe).toHaveAttribute("aria-valuenow", "51");
    const frame = (await page.locator(".draw-frame").boundingBox())!;
    await page.mouse.move(frame.x + frame.width * 0.51, frame.y + frame.height / 2);
    await page.mouse.down();
    await page.mouse.move(frame.x + frame.width * 0.75, frame.y + frame.height / 2);
    await page.mouse.up();
    await expect(wipe).toHaveAttribute("aria-valuenow", "75");
    await button("Good").click();
    await expect(button("Good")).toHaveAttribute("aria-pressed", "true");
    await button("Back to 3D").click();
    await button("WorldVerse").click();
    await expect(button("Atlas 1")).toHaveCount(0);
    await page.getByRole("combobox", { name: "Hidden camera" }).selectOption(sensor.id);
    await button("Draw this view").click();
    await expect(page.getByRole("slider", { name: "Real photo / WorldVerse" })).toBeVisible();
    expect(requests[1]).toMatchObject({ hiddenSensorId: sensor.id, model: "worldverse" });
    await shot("hidden-camera");
    await button("Bad").click();
    await expect(button("Bad")).toHaveAttribute("aria-pressed", "true");
    await page.locator(".stage canvas").press("ArrowRight");
    await expect(page.locator(".draw-frame")).toHaveCount(0);
    await button("Atlas").click();
    await expect(button("WorldVerse 1")).toHaveCount(0);
    await button("Atlas 1").click();
    await expect(wipe).toBeVisible();
    await expect(button("Good")).toHaveAttribute("aria-pressed", "true");
    await shot("history");
    await page.setViewportSize({ width: 820, height: 700 });
    const stage = (await page.locator(".stage").boundingBox())!;
    const resized = (await page.locator(".draw-frame").boundingBox())!;
    const scale = Math.min(stage.width / 1280, stage.height / 720);
    // CSS layout rounds fractional pixel boundaries.
    expect(resized.width).toBeCloseTo(1280 * scale, 0);
    expect(resized.height).toBeCloseTo(720 * scale, 0);
    expect(resized.x + resized.width / 2).toBeCloseTo(stage.x + stage.width / 2, 0);
    expect(resized.y + resized.height / 2).toBeCloseTo(stage.y + stage.height / 2, 0);
    await button("Back to 3D").click();
    await page.setViewportSize({ width, height });
    await page.getByRole("combobox", { name: "Hidden camera" }).selectOption("");
    await expect(page.getByText("125 left")).toBeVisible();
    await button("Auto").click();
    await expect(button("Auto")).toHaveAttribute("aria-pressed", "true");
    await expect.poll(() => requests.length).toBe(3);
    expect(requests[2]?.automatic).toBe(true);
    await expect(page.locator(".stage canvas")).not.toHaveAttribute("inert", "");
    await expect(page.locator(".draw-auto img")).toBeVisible();
    await expect(wipe).toHaveCount(0);
    await shot("auto");
    await page.locator(".stage canvas").press("ArrowRight");
    await expect(page.locator(".draw-auto img")).toHaveCount(0);
    await expect(page.locator(".draw-auto img")).toBeVisible();
    await button("Back to 3D").click();
    await expect(button("Auto")).toHaveAttribute("aria-pressed", "false");
    expect(requests).toHaveLength(4);
    expect(errors).toEqual([]);
  });
}
