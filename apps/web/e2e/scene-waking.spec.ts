import { expect, test } from "@playwright/test";
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { pick as pickView } from "./sceneViews";

const live = resolve(import.meta.dirname, "../../../tools/live");
/** A folder for timed screenshots of the first seconds, or unset for none. */
const shots = process.env.WAKING_SHOTS;
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

interface Mark {
  at: number;
  waking: string | null;
  mesh: number;
}

test("a joining phone wakes the view, then settles", async ({ page }) => {
  const state = resolve(tmpdir(), "room-" + randomUUID());
  const env = { ...process.env, LIVE_STATE: state };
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
    const stage = page.locator(".stage");
    await expect(stage).not.toHaveAttribute("data-waking");
    // Every change of the waking state and the mesh count, in wall-clock time.
    await page.evaluate(() => {
      const host = document.querySelector<HTMLElement>(".stage");
      if (!host) throw Error("No stage");
      const marks: Mark[] = [];
      (window as unknown as { marks: Mark[] }).marks = marks;
      const note = () => {
        const waking = host.dataset.waking ?? null;
        const mesh = Number(host.dataset.mesh ?? 0);
        const last = marks.at(-1);
        if (last?.waking !== waking || last.mesh !== mesh)
          marks.push({ at: Date.now(), waking, mesh });
      };
      note();
      new MutationObserver(note).observe(host, { attributes: true });
    });
    const spawned = Date.now();
    phone = spawn(resolve(live, ".venv/bin/python"), ["-m", "sim", api + "/scenes/" + scene], {
      cwd: live,
      env,
      stdio: "ignore",
    });
    if (shots) {
      mkdirSync(shots, { recursive: true });
      for (const after of [300, 600, 900, 1200, 1600, 2000, 3000, 5000, 9000]) {
        const wait = spawned + after - Date.now();
        if (wait > 0) await page.waitForTimeout(wait);
        const name = String(Date.now() - spawned).padStart(5, "0") + "ms.png";
        await page.screenshot({ path: resolve(shots, name) });
      }
    }
    // The synthetic phone builds within seconds, so read the recorded marks
    // rather than racing a poll against a short waking period.
    await expect.poll(() => stage.getAttribute("data-mesh").then(Number)).toBeGreaterThan(0);
    await expect(stage).not.toHaveAttribute("data-waking", { timeout: 30_000 });
    const marks = await page.evaluate(() => (window as unknown as { marks: Mark[] }).marks);
    const first = (match: (m: Mark, i: number) => boolean) => {
      const m = marks.find(match);
      return m ? m.at - spawned : null;
    };
    const timings = {
      joined: first((m) => m.waking === "joined"),
      pose: first((m) => m.waking === "pose"),
      coarse: first((m) => m.waking === "coarse"),
      mesh: first((m) => m.mesh > 0),
      settled: first((m, i) => i > 0 && !m.waking && !!marks[i - 1]?.waking),
    };
    console.info("WAKING", JSON.stringify(timings));
    const woke = first((m) => m.waking !== null);
    expect(woke).not.toBeNull();
    expect(timings.mesh).not.toBeNull();
    // The surface comes so soon now that it can be there first. Then there is little to
    // wake: the marker must not stay long over it.
    if ((woke ?? 0) >= (timings.mesh ?? 0))
      expect((timings.settled ?? Infinity) - (woke ?? 0)).toBeLessThan(5000);
    // The marker stands on a pose. Whether the preview colour (coarse) shows
    // first is a race here: the synthetic phone's first photo can land before
    // its video decodes, and then the finer layer rightly wins. Unit tests
    // cover the coarse step.
    expect(timings.pose ?? timings.coarse).not.toBeNull();
    expect(timings.settled).not.toBeNull();
    expect(errors).toEqual([]);
  } finally {
    phone?.kill();
    await page.close();
    execFileSync(resolve(live, "scripts/dev-down.sh"), [], { env });
  }
});

test("a preview-only phone follows Live and the timeline, then leaves", async ({ page }) => {
  const env = {
    ...process.env,
    LIVE_STATE: resolve(tmpdir(), "room-" + randomUUID()),
    API_WRITE_TOKEN: "",
  };
  let phone: ChildProcess | undefined;
  try {
    const { api, scene } = JSON.parse(
      execFileSync(resolve(live, "scripts/dev-up.sh"), ["--synthetic", "--no-workers"], {
        env,
        encoding: "utf8",
      }),
    ) as { api: string; scene: string };
    await page.route("**/api/v1/scenes/**", async (route) => {
      const url = new URL(route.request().url());
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      await route.fulfill({ response });
    });
    // Watch publishes real preview and pose packets without building mesh.
    phone = spawn(
      resolve(live, ".venv/bin/python"),
      [
        "-c",
        `
import asyncio, sys
from link import Publisher
from sim.__main__ import publish
async def watch():
    link = Publisher(sys.argv[1], "Watch", True)
    link.dial.pin = "Watch"
    await link.connect("iPhone", "phone")
    await publish(link, [])
asyncio.run(watch())
`,
        api + "/scenes/" + scene,
      ],
      { cwd: live, env, stdio: "ignore" },
    );
    await page.goto("/scene.html#" + scene);
    const stage = page.locator(".stage");
    await expect(stage).toHaveAttribute("data-waking", "coarse");
    if (shots) {
      mkdirSync(shots, { recursive: true });
      // Capture the preview after its 500 ms opacity ramp.
      await page.waitForTimeout(750);
      await page.screenshot({ path: resolve(shots, "preview.png"), scale: "css" });
    }
    await pickView(page, "Live");
    await expect(stage).not.toHaveAttribute("data-waking");
    await pickView(page, "Live");
    await expect(stage).toHaveAttribute("data-waking", "coarse");
    await page.getByRole("slider", { name: "Time" }).press("Home");
    await expect(stage).toHaveAttribute("data-at", /^\d+$/);
    await expect(stage).not.toHaveAttribute("data-waking");
    await page.getByRole("button", { name: "Now", exact: true }).click();
    await expect(stage).toHaveAttribute("data-waking", "coarse");
    // asyncio cancellation runs the publisher's LiveKit disconnect handler.
    phone.kill("SIGINT");
    await expect(stage).toHaveAttribute("data-cameras", "0");
    await expect(stage).not.toHaveAttribute("data-waking");
  } finally {
    phone?.kill();
    await page.close();
    execFileSync(resolve(live, "scripts/dev-down.sh"), [], { env });
  }
});
