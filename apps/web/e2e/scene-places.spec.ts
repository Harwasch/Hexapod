import { captureUX } from "./sceneShots";
import { seekTo } from "./timelineAxis";
import { expect, test } from "@playwright/test";
import { execFileSync, spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { resolve } from "node:path";
import { tmpdir } from "node:os";
import type { Snapshot } from "../src/scene/store";

const live = resolve(import.meta.dirname, "../../../tools/live");
const shots = process.env.PLACE_SHOTS === "1";
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

test("register a second scan, replay both boundaries and move the revisit", async ({
  page,
  request,
}) => {
  const state = resolve(tmpdir(), "places-" + randomUUID());
  const env = { ...process.env, LIVE_STATE: state, API_WRITE_TOKEN: "" };
  const { api, scene } = JSON.parse(
    execFileSync(resolve(live, "scripts/dev-up.sh"), ["--synthetic", "--no-workers"], {
      env,
      encoding: "utf8",
    }),
  ) as { api: string; scene: string };
  const root = api + "/scenes";
  const created = new Set<string>();
  let parked: ReturnType<typeof spawn> | undefined;
  let worker: ReturnType<typeof spawn> | undefined;
  let publisher: ReturnType<typeof spawn> | undefined;
  const shot = async (name: string) => {
    if (!shots) return;
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({
      path: resolve(live, "../../docs/images/live-reality/" + name + ".jpg"),
      quality: 69,
    });
  };
  try {
    await request.delete(root + "/" + scene);
    const [baseline, walk] = JSON.parse(
      execFileSync(
        ".venv/bin/python",
        [
          "-c",
          `
import json
from sim.places import baseline, walk, evidence
mesh=baseline()
print(json.dumps([evidence(walk(mesh,None,83)[0]),evidence(walk(mesh,-0.84,109)[0])]))
`,
        ],
        { cwd: live, encoding: "utf8", maxBuffer: 4 * 1024 * 1024 },
      ),
    ) as [unknown[], unknown[]];
    const start = async (name: string, keyframes: unknown[], fresh: boolean) => {
      const scanId = randomUUID();
      const location = { latitude: 0, longitude: name === "Living room" ? 0 : 1 };
      const response = await request.post(root + "/phone", {
        data: { scanId, name, location, simulated: true, keyframes, choice: fresh ? "new" : null },
      });
      expect(response.status()).toBe(201);
      const data = (await response.json()) as { sceneId: string; identity: string };
      created.add(data.sceneId);
      return { scanId, ...data };
    };
    const stop = async (scan: string) => {
      const r = await request.post(root + "/phone/" + scan + "/stop");
      expect(r.status()).toBe(200);
    };
    const first = await start("Living room", baseline, true);
    const path = root + "/" + first.sceneId;
    const snapshot = async (id: string) =>
      (await (await request.get(root + "/" + id + "/snapshot")).json()) as Snapshot;
    publisher = spawn(
      ".venv/bin/python",
      ["-m", "sim", path, "--sensor", first.identity.slice(7)],
      { cwd: live, env, stdio: "ignore" },
    );
    await expect
      .poll(async () => (await (await request.get(root + "/active")).json()) as string[])
      .toContain(first.sceneId);
    await stop(first.scanId);
    const other = await start("Reading corner", baseline.slice(0, 4), true);
    await stop(other.scanId);
    // Its distant GPS cell excludes the other place until the operator overrides it.
    const scanId = randomUUID();
    const result = await request.post(root + "/phone", {
      data: {
        name: "Living room",
        scanId,
        provisional: true,
        simulated: true,
        location: { latitude: 0, longitude: 0 },
      },
    });
    expect(result.status()).toBe(201);
    const provisional = ((await result.json()) as { sceneId: string }).sceneId;
    created.add(provisional);
    const join = await request.post(root + "/phone/" + scanId + "/match", {
      data: { keyframes: walk },
    });
    expect(join.status()).toBe(200);
    expect(((await join.json()) as { sceneId: string }).sceneId).toBe(first.sceneId);
    await stop(scanId);
    const source = await snapshot(first.sceneId);
    expect(source.scans?.map((s) => s.id)).toEqual([first.scanId, scanId]);
    expect((await request.get(root + "/" + provisional)).status()).toBe(404);
    await request.post(path + "/build", { data: { scanId, quality: "fast", keepImproving: true } });
    // This worker survives the correction. The mixed tile must be replaced
    // using only the first visit, without restarting the worker or publisher.
    worker = spawn(".venv/bin/python", ["-m", "buildup", path], {
      cwd: live,
      env,
      stdio: "ignore",
    });
    const tileEvidence = async () =>
      (await snapshot(first.sceneId)).elements.find((e) => e.id === "tile:place")?.evidenceRefs;
    await expect.poll(tileEvidence, { timeout: 15000 }).toHaveLength(baseline.length + walk.length);
    const revisit = source.scans?.find((row) => row.id === scanId)?.sensorId;
    if (!revisit) throw new Error("Missing revisit sensor");
    parked = spawn(".venv/bin/python", ["-m", "sim", path, "--sensor", revisit], {
      cwd: live,
      env,
      stdio: "ignore",
    });
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html");
    await expect(page.getByRole("list").getByRole("link")).toHaveCount(2);
    await expect(page.getByText("Live", { exact: true })).toBeVisible();
    await expect(page.locator(".scene-thumbnail img")).toHaveCount(2);
    await page
      .locator(".scene-thumbnail img")
      .evaluateAll((images) => Promise.all(images.map((i) => (i as HTMLImageElement).decode())));
    await captureUX(page, "index");
    await shot("places-index");
    await page.getByRole("link", { name: /Living room/ }).click();
    await expect(page.getByRole("slider")).toBeVisible();
    await expect(page.locator(".scan-interval")).toHaveCount(2);
    await expect(page.locator(".stage")).toHaveAttribute("data-keyframes", /^[1-9]/);
    await page.getByRole("button", { name: "History" }).click();
    const panel = page.getByRole("region", { name: "History" });
    await expect(panel.getByRole("button", { name: /Jump to scan/ })).toHaveCount(2);
    await panel.getByRole("button", { name: "Jump to scan 1" }).click();
    await expect(page.locator(".now")).toHaveAttribute("aria-pressed", "false");
    await page.getByRole("button", { name: "Now", exact: true }).click();
    await expect(page.getByRole("img", { name: "Live" })).toBeVisible();
    const connected = page.locator("article[data-level] .preview video");
    await expect(connected).toHaveCount(2);
    await expect
      .poll(() =>
        connected.evaluateAll((videos) =>
          videos.every((video) => (video as HTMLVideoElement).readyState >= 2),
        ),
      )
      .toBe(true);
    await expect(page.locator(".stage canvas")).toHaveAttribute("data-real-textured", /^[1-9]/);
    await shot("place-timeline");
    // Pressing Now closed the sheet.
    await page.getByRole("button", { name: "History" }).click();
    await panel.getByRole("button", { name: "Move scan 2" }).click();
    await panel.getByLabel("Destination").selectOption(other.sceneId);
    await panel.getByRole("button", { name: "Move", exact: true }).click();
    await expect(page.locator(".scan-interval")).toHaveCount(1);
    expect((await snapshot(other.sceneId)).scans?.map((s) => s.id)).toContain(scanId);
    await expect.poll(tileEvidence, { timeout: 15000 }).toHaveLength(baseline.length);
    await expect(connected).toHaveCount(1);
    expect(parked.exitCode).toBeNull();
    const beforeMove = Date.parse(source.scans?.[1]?.stoppedAt ?? "") + 1;
    await seekTo(page, beforeMove);
    // The past is shown as it is now known: the moved scan is not here at any time.
    await expect(page.locator(".now")).toHaveAttribute("aria-pressed", "false");
    await expect(page.locator(".scan-interval")).toHaveCount(1);
    await page.getByRole("button", { name: "Now", exact: true }).click();
    await expect(page.locator(".scan-interval")).toHaveCount(1);
    expect(
      (await tileEvidence())?.every((ref) => ref.startsWith("kf:" + first.identity.slice(7) + ":")),
    ).toBe(true);
  } finally {
    await page.close();
    parked?.kill();
    worker?.kill();
    publisher?.kill();
    for (const id of created) await request.delete(root + "/" + id);
    execFileSync(resolve(live, "scripts/dev-down.sh"), { env });
  }
});
