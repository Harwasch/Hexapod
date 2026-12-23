import { expect, test } from "@playwright/test";
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";

const live = resolve(import.meta.dirname, "../../../tools/live");
const shots = process.env.BUILDUP_SHOTS === "1";
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

test("scan projects the phone image, then draws additive Spark tiles", async ({ page }) => {
  const state = resolve(tmpdir(), "room-" + randomUUID());
  const env = { ...process.env, LIVE_STATE: state };
  const stamp = state + "/first-frame";
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  let phone: ChildProcess | undefined;
  try {
    const { api, scene } = JSON.parse(
      execFileSync(resolve(live, "scripts/dev-up.sh"), ["--synthetic"], { env, encoding: "utf8" }),
    ) as { api: string; scene: string };
    await page.route("**/api/v1/scenes/**", async (route) => {
      const url = new URL(route.request().url());
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html#" + scene);
    await expect(page.getByRole("slider", { name: "Time" })).toBeVisible();
    const canvas = page.locator(".stage canvas");
    const count = (key: string) => canvas.getAttribute("data-" + key).then(Number);
    // The page and worker are listening before the first frame. Start timing in
    // the publisher, before render/encode, independently of any receiver.
    phone = spawn(
      resolve(live, ".venv/bin/python"),
      ["-m", "sim", api + "/scenes/" + scene, "--first-frame", stamp],
      { cwd: live, env, stdio: "ignore" },
    );
    await expect.poll(() => existsSync(stamp)).toBe(true);
    const start = Number(readFileSync(stamp, "utf8"));
    await expect.poll(() => count("photo-at")).toBeGreaterThan(start);
    const photo = (await count("photo-at")) - start;
    await expect(page.locator(".stage")).toHaveAttribute("data-keyframes", /^[1-9]/);
    if (shots)
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/keyframes.jpg"),
        quality: 80,
      });
    await expect.poll(() => count("splat-at"), { timeout: 30000 }).toBeGreaterThan(start);
    const splat = (await count("splat-at")) - start;
    const first = await count("first-splats");
    expect(first).toBeGreaterThan(0);
    await expect.poll(() => count("splats")).toBeGreaterThan(first);
    await expect.poll(() => count("tiles")).toBeGreaterThan(1);
    console.info("BUILDUP", JSON.stringify({ photo, splat, first, grown: await count("splats") }));
    expect(photo).toBeLessThan(2000);
    expect(splat).toBeGreaterThan(photo);
    expect(splat).toBeLessThan(30000);
    if (shots) {
      await expect.poll(() => count("tiles")).toBeGreaterThanOrEqual(3);
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/buildup.jpg"),
        quality: 80,
      });
    }
    await expect(page.locator('[data-sensor="iPhone"]')).toContainText("Simulated");
    await expect(page.getByRole("button", { name: "Real", exact: true })).toHaveAttribute(
      "title",
      /Inferred/,
    );
    expect(errors).toEqual([]);
  } finally {
    phone?.kill();
    await page.close();
    rmSync(stamp, { force: true });
    execFileSync(resolve(live, "scripts/dev-down.sh"), [], { env });
  }
});
