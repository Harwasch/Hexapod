import { timeMenu } from "./timelineAxis";
import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import type { Snapshot } from "../src/scene/store";
import { pick as pickView } from "./sceneViews";

const live = resolve(import.meta.dirname, "../../../tools/live");
const photos = process.env.REALITY_SHOTS === "1";
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: photos ? 2 : 1,
  trace: "off",
});
interface Reading {
  ms: number;
  truth: number[] | null;
  moved: boolean;
  caught: number | null;
}
function percentile(values: number[], p: number) {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.ceil(p * sorted.length) - 1] ?? Infinity;
}

test("three cameras track a person and pet, rebuild only the chair and rewind", async ({
  page,
  request,
}) => {
  test.setTimeout(100000);
  const state = resolve(tmpdir(), "reality-" + randomUUID());
  const env = { ...process.env, LIVE_STATE: state };
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  try {
    const { api, scene } = JSON.parse(
      execFileSync(resolve(live, "scripts/dev-up.sh"), ["--reality"], { env, encoding: "utf8" }),
    ) as { api: string; scene: string };
    const path = api + "/scenes/" + scene;
    async function snapshot() {
      return (await (await request.get(path + "/snapshot")).json()) as Snapshot;
    }
    await page.route("**/api/v1/scenes/**", async (route) => {
      const url = new URL(route.request().url());
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html#" + scene);
    const stage = page.locator(".stage");
    await expect(stage).toHaveAttribute("data-cameras", "3", { timeout: 25000 });
    await expect(stage).toHaveAttribute("data-tiles", /^[1-9]\d+$/);
    await expect(page.getByText("Simulated")).toHaveCount(3);
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            Array.from(document.querySelectorAll("video")).filter((v) => v.currentTime > 0).length,
        ),
      )
      .toBe(3);
    const before = await snapshot();
    writeFileSync(resolve(state, "play"), "");
    await expect(stage).toHaveAttribute("data-movers", /person/);
    await expect(stage).toHaveAttribute("data-movers", /pet/);
    await expect(stage).toHaveAttribute("data-moved", "1");
    await page.getByRole("button", { name: "Expand timeline" }).click();
    await expect(page.locator(".trace[data-row=changes] > g").first()).toBeVisible();
    await timeMenu(page, "events");
    await expect(page.getByRole("button", { name: "Jump to Chair moved" })).toBeVisible();
    await page.keyboard.press("Escape");
    if (photos) {
      await pickView(page, "Trail");
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/reality-live.jpg"),
        quality: 78,
      });
      await pickView(page, "Trail");
    }
    const after = await snapshot();
    const moved = after.events.find((e) => e.kind === "moved");
    expect(moved?.elementRefs).toEqual(["chair"]);
    for (const old of before.elements) {
      const latest = after.elements.find((e) => e.id === old.id);
      if (old.id === "chair") {
        expect(latest?.version).toBeGreaterThan(old.version);
        expect(latest?.parts).not.toEqual(old.parts);
        expect(latest?.evidenceRefs).toHaveLength(3);
      } else expect(latest).toEqual(old);
    }
    await expect(stage).toHaveAttribute("data-movers", "");
    const readings = readFileSync(resolve(state, "truth.json"), "utf8")
      .trim()
      .split("\n")
      .map((line) => JSON.parse(line) as Reading);
    const samples = await page.evaluate(() => window.sceneBench.samples);
    const people = samples.filter((s) => s.topic === "person" && s.provenance === "observed");
    const matched = people.flatMap((s) => {
      const truth = readings.find((r) => r.ms === s.ms)?.truth;
      const pose = s.pose;
      if (!truth || !pose) return [];
      return [
        {
          delay: s.drawn - s.ms,
          error: Math.hypot(...truth.map((v, i) => v - (pose[i] ?? Infinity))),
        },
      ];
    });
    const first = readings.find((r) => r.truth);
    const delay = matched.map((m) => m.delay);
    const error = matched.map((m) => m.error);
    const appearance = (people[0]?.drawn ?? Infinity) - (first?.ms ?? 0);
    const caught =
      (readings.find((r) => r.caught)?.caught ?? Infinity) -
      (readings.find((r) => r.moved)?.ms ?? 0);
    console.info("Reality", JSON.stringify({ appearance, caught, delay, error }));
    expect(matched.length).toBeGreaterThan(10);
    expect(appearance).toBeLessThan(1000);
    expect(percentile(delay, 0.95)).toBeLessThan(1000);
    expect(percentile(error, 0.95)).toBeLessThan(0.15);
    expect(caught).toBeGreaterThan(0);
    expect(Number.isFinite(caught)).toBe(true);
    expect(samples.some((s) => s.topic === "person" && s.provenance === "predicted")).toBe(true);
    await timeMenu(page, "events");
    await page.getByRole("button", { name: "Jump to Chair moved" }).click();
    await expect(stage).toHaveAttribute("data-movers", /person/);
    await expect(stage).toHaveAttribute("data-movers", /pet/);
    if (photos)
      await page.screenshot({
        path: resolve(live, "../../docs/images/live-reality/reality.jpg"),
        quality: 78,
      });
    await timeMenu(page, "events");
    await page
      .getByRole("button", { name: /^Jump to .* entered$/ })
      .first()
      .click();
    await expect(stage).toHaveAttribute("data-moved", "0");
    await page.getByRole("button", { name: "Play", exact: true }).click();
    await page.getByRole("button", { name: "Pause", exact: true }).click();
    await page.getByRole("button", { name: "Now", exact: true }).click();
    await expect(stage).toHaveAttribute("data-moved", "1");
    await expect(stage).toHaveAttribute("data-movers", "");
    // The HTTP writer can correct an event even when no more room packets arrive.
    const lost = (await snapshot()).events.find(
      (e) => e.kind === "lost" && e.payload.label === "person",
    );
    if (!lost) throw Error("missing lost observation");
    const response = await request.post(path + "/versions", {
      data: {
        op: "event",
        event: {
          kind: "occluded",
          revises: lost.id,
          elementRefs: lost.elementRefs,
          time: lost.time,
          payload: { label: "person", provenance: "inferred" },
        },
      },
    });
    expect(response.ok()).toBe(true);
    await page.reload();
    await page.getByRole("button", { name: "Expand timeline" }).click();
    await timeMenu(page, "events");
    await expect(page.getByRole("button", { name: "Jump to Person occluded" })).toBeVisible();
    await page.getByRole("button", { name: "Jump to Chair moved" }).click();
    await expect(stage).toHaveAttribute("data-movers", /person/);
    await expect(stage).toHaveAttribute("data-moved", "1");
    expect(errors).toEqual([]);
  } finally {
    await page.close();
    execFileSync(resolve(live, "scripts/dev-down.sh"), [], { env });
  }
});
