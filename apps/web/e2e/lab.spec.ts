import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";

import { expect, type Page, test } from "@playwright/test";

interface Lab {
  __labStage?: {
    tier: "low" | "mid" | "high";
    renderer: { getPixelRatio(): number; getContext(): WebGL2RenderingContext };
  };
  __lab?: {
    state: string;
    error?: string;
    scene?: { progress?(): number; debug?(command: string): void };
  };
}

/** Robot's eye, the 3D lab prototype: poster first, WebGL after load, a still for reduced motion. */
for (const page of ["robot-eye"] as const) {
  test.describe(`lab ${page}`, () => {
    test("paints the poster, then runs WebGL", async ({ page: tab }) => {
      await tab.goto(`/lab/${page}/?tier=low`);
      await expect(tab.locator(".lab-poster img")).toBeVisible();
      await expect(tab.getByRole("heading", { level: 1 })).toBeVisible();
      await tab.mouse.wheel(0, 10);
      await tab.waitForFunction(
        () => {
          const state = (window as unknown as Lab).__lab?.state;
          return state === "live" || state === "error";
        },
        null,
        {
          timeout: 120_000,
        },
      );
      expect(await tab.evaluate(() => (window as unknown as Lab).__lab?.error ?? "")).toBe("");
      await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "live");
      const gl = await tab.evaluate(() => {
        const canvas = document.querySelector<HTMLCanvasElement>("canvas.lab-gl");
        return !!canvas && canvas.width > 0 && !!canvas.getContext("webgl2");
      });
      expect(gl).toBe(true);
      const pause = tab.getByRole("button", { name: "Pause animation" });
      await pause.click();
      await expect(tab.getByRole("button", { name: "Play animation" })).toBeVisible();
    });

    test("reduced motion keeps the still poster and loads no 3D", async ({ browser }) => {
      const context = await browser.newContext({ reducedMotion: "reduce" });
      const tab = await context.newPage();
      const chunks: string[] = [];
      tab.on("request", (request) => {
        if (/\/scene\.ts|scene-.*\.js/.test(request.url())) chunks.push(request.url());
      });
      await tab.goto(`/lab/${page}/`);
      await tab.mouse.wheel(0, 200);
      await tab.waitForTimeout(1500);
      await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "still");
      await expect(tab.locator(".lab-poster img")).toBeVisible();
      expect(chunks).toEqual([]);
      await context.close();
    });

    test("without WebGL the poster stays and Reserve still works", async ({ browser }) => {
      const context = await browser.newContext();
      // No WebGL at all: getContext returns null for every webgl context type.
      await context.addInitScript({
        content: `{const g=HTMLCanvasElement.prototype.getContext;HTMLCanvasElement.prototype.getContext=function(t,...r){return String(t).startsWith("webgl")?null:g.call(this,t,...r)}}`,
      });
      const tab = await context.newPage();
      await tab.goto(`/lab/${page}/?ref=lab_test`);
      await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "none");
      const reserve = tab.getByRole("link", { name: "Reserve a 2027 slot" });
      await expect(reserve).toHaveAttribute("href", /\/offers\/restoration\?ref=lab_test#reserve$/);
      await context.close();
    });
  });
}

/**
 * The restoration film hero, on the offer page and at the lab's old address: poster first, the
 * film player (a 2D canvas, no three.js) after load, story position following scroll position.
 */
// The engine's code and three.js; story.css (the stage's layout) is shared and allowed.
const NO_ENGINE = /restorationScene|lab\/engine\/[^?]*\.ts|story-.*\.js|\/three[./-]|three\.module/;

async function live(tab: Page): Promise<void> {
  await tab.waitForFunction(
    () => {
      const state = (window as unknown as Lab).__lab?.state;
      return state === "live" || state === "error" || state === "none";
    },
    null,
    { timeout: 60_000 },
  );
  expect(await tab.evaluate(() => (window as unknown as Lab).__lab?.error ?? "")).toBe("");
  await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "live");
}

for (const path of ["/offers/restoration/", "/lab/hillside/"] as const) {
  test.describe(`film hero ${path}`, () => {
    test("paints the poster and headline, plays the film on a 2D canvas, and scroll drives it", async ({
      page: tab,
    }) => {
      await tab.route("**/api/v1/offers/**", (route) =>
        route.fulfill({ status: 202, json: { status: "received" } }),
      );
      const engine: string[] = [];
      tab.on("request", (request) => {
        if (NO_ENGINE.test(request.url())) engine.push(request.url());
      });
      await tab.goto(path);
      await expect(tab.locator(".lab-poster img")).toBeVisible();
      await expect(tab.getByRole("heading", { level: 1 })).toHaveText("Rangehand works outdoors.");
      await expect(tab.locator(".lab-sim")).toHaveText("Simulated");
      await tab.mouse.move(400, 300);
      await tab.mouse.wheel(0, 10);
      await live(tab);
      const drawn = await tab.evaluate(() => {
        const canvas = document.querySelector<HTMLCanvasElement>("canvas.lab-gl");
        const ctx = canvas?.getContext("2d");
        if (!canvas || !ctx) return false;
        const { data } = ctx.getImageData(canvas.width / 2, canvas.height / 2, 1, 1);
        return canvas.width > 0 && (data[0] ?? 0) + (data[1] ?? 0) + (data[2] ?? 0) > 0;
      });
      expect(drawn).toBe(true);
      const progress = () =>
        tab.evaluate(() => (window as unknown as Lab).__lab?.scene?.progress?.() ?? -1);
      await tab.evaluate(() => (window as unknown as Lab).__lab?.scene?.debug?.("p=0.4"));
      const start = await progress();
      for (let i = 0; i < 8; i += 1) await tab.mouse.wheel(0, 120);
      await expect.poll(progress).toBeGreaterThan(start + 0.01);
      const ahead = await progress();
      for (let i = 0; i < 8; i += 1) await tab.mouse.wheel(0, -120);
      await expect.poll(progress).toBeLessThan(ahead - 0.01);
      // The counters follow the film.
      await expect(tab.locator("[data-counter=removed]")).not.toHaveText("412");
      await tab.getByRole("button", { name: "Pause animation" }).click();
      await expect(tab.getByRole("button", { name: "Play animation" })).toBeVisible();
      // Paused: the story stands while the page scrolls.
      const held = await progress();
      for (let i = 0; i < 4; i += 1) await tab.mouse.wheel(0, 120);
      await tab.waitForTimeout(400);
      expect(await progress()).toBe(held);
      expect(engine).toEqual([]);
    });

    test("reduced motion keeps the still poster with the final numbers and loads no film", async ({
      browser,
    }) => {
      const context = await browser.newContext({ reducedMotion: "reduce" });
      const tab = await context.newPage();
      const film: string[] = [];
      tab.on("request", (request) => {
        if (/\/film\/|lab\/film\/player|player-.*\.js/.test(request.url()))
          film.push(request.url());
      });
      await tab.goto(path);
      await tab.mouse.wheel(0, 200);
      await tab.waitForTimeout(1500);
      await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "still");
      await expect(tab.locator(".lab-poster img")).toBeVisible();
      await expect(tab.locator("[data-counter=removed]")).toHaveText("412");
      await expect(tab.locator("[data-counter=acres]")).toHaveText("3.2");
      expect(film).toEqual([]);
      await context.close();
    });

    test("without JavaScript the poster and the prices are there", async ({ browser }) => {
      const context = await browser.newContext({ javaScriptEnabled: false });
      const tab = await context.newPage();
      await tab.goto(path);
      await expect(tab.locator(".lab-poster img")).toBeVisible();
      await expect(tab.getByRole("heading", { level: 1 })).toHaveText("Rangehand works outdoors.");
      await expect(tab.locator("#pricing")).toBeAttached();
      await expect(tab.getByRole("form", { name: "Reserve a 2027 slot" })).toBeAttached();
      await context.close();
    });
  });
}

/* ---------- Scroll traces: trackpad, mouse wheel, touch ---------- */

interface Sample {
  now: number;
  u: number;
  target: number;
  t: number;
  v: number;
  frame: number;
  drawn: number;
  chapter: string;
  scrollY: number;
}

declare global {
  interface Window {
    __film?: Sample;
    __filmTrace?: Sample[];
  }
}

interface Chapter {
  id: string;
  start: number;
  frames: number;
}

/** The player's speed cap over authored speed (runway.ts CAP), and float slack. */
const CAP = 1.5;
const ORDER = ["opening", "descent", "chase", "overview", "map", "end"];
/** Runway screens past which the stage has left the screen: 8.3 pinned plus the 1 it leaves over. */
const RUNWAY_GONE = 9.3;

/** Script errors per page: a throw inside the player's frame loop would stop the film. */
const pageErrors = new WeakMap<Page, string[]>();

async function traced(tab: Page, path = "/lab/hillside/"): Promise<Chapter[]> {
  const errors: string[] = [];
  pageErrors.set(tab, errors);
  tab.on("pageerror", (error) => errors.push(`${error.message}\n${error.stack ?? ""}`));
  await tab.route("**/api/v1/offers/**", (route) =>
    route.fulfill({ status: 202, json: { status: "received" } }),
  );
  await tab.goto(path);
  await tab.evaluate(() => window.dispatchEvent(new Event("pointerdown")));
  await live(tab);
  await tab.evaluate(() => (window as unknown as Lab).__lab?.scene?.debug?.("trace"));
  return tab.evaluate(async () => {
    const manifest = (await (await fetch("/film/manifest.json")).json()) as {
      chapters: Chapter[];
    };
    return manifest.chapters;
  });
}

/** Scrolls by gestures until the runway reaches `until` screens, then lets the story settle. */
async function drive(tab: Page, until: number, gesture: () => Promise<void>): Promise<Sample[]> {
  for (let i = 0; i < 60; i += 1) {
    const u = await tab.evaluate(() => window.__film?.u ?? 0);
    if (u >= until) break;
    await gesture();
  }
  await tab
    .waitForFunction(
      () => {
        const f = window.__film;
        return !!f && Math.abs(f.t - f.target) < 1e-3 && f.drawn === f.frame;
      },
      null,
      // The story may trail by the whole film at the cap (about 17 s) on a loaded machine.
      { timeout: 60_000 },
    )
    .catch(async (error: unknown) => {
      throw new Error(
        `${String(error)}: ${JSON.stringify(await tab.evaluate(() => window.__film))} ${(pageErrors.get(tab) ?? []).join(" | ")}`,
      );
    });
  expect(pageErrors.get(tab) ?? []).toEqual([]);
  return tab.evaluate(() => window.__filmTrace ?? []);
}

/** Checks a forward fling's trace and saves it for the QA notes. */
async function check(name: string, trace: Sample[], chapters: Chapter[]): Promise<void> {
  expect(trace.length).toBeGreaterThan(30);
  // 1. The story never advances faster than the cap.
  let peak = 0;
  // While the stage is on screen: once it has scrolled away, the story jumps to the page, unseen.
  const gone = (s: Sample) => s.u >= RUNWAY_GONE;
  for (let i = 1; i < trace.length; i += 1) {
    const a = trace[i - 1]!;
    const b = trace[i]!;
    if (gone(a) || gone(b)) continue;
    const dt = Math.min(0.1, (b.now - a.now) / 1000);
    if (dt <= 0) continue;
    peak = Math.max(peak, Math.abs(b.t - a.t) / dt);
  }
  const dir = process.env.FILM_QA_DIR;
  if (dir) {
    await mkdir(dir, { recursive: true });
    await writeFile(
      join(dir, `${name}.json`),
      JSON.stringify({ name, cap: CAP, peak, chapters, trace }),
    );
  }
  expect(peak).toBeLessThanOrEqual(CAP * 1.001);
  // 2. Every chapter up to the map, in order, each with at least one frame drawn.
  const seen = trace.map((s) => s.chapter).filter((c, i, all) => c !== all[i - 1]);
  expect(seen.length).toBeGreaterThanOrEqual(ORDER.indexOf("map") + 1);
  expect(seen).toEqual(ORDER.slice(0, seen.length));
  const of = (frame: number) =>
    chapters.find((c) => frame >= c.start && frame < c.start + c.frames)?.id;
  const drawn = new Set(trace.filter((s) => s.drawn >= 0).map((s) => of(s.drawn)));
  for (const id of ORDER.slice(0, ORDER.indexOf("map") + 1)) expect(drawn).toContain(id);
  test.info().annotations.push({
    type: "film-trace",
    description: JSON.stringify({ name, samples: trace.length, peak: peak.toFixed(3) }),
  });
}

/** At the end of the map hold the prices are at the bottom of the screen, next. */
async function pricesAfterMap(tab: Page): Promise<void> {
  const at = await tab.evaluate(() => {
    const stage = document.querySelector<HTMLElement>("[data-lab-stage]")!;
    const pin = stage.querySelector<HTMLElement>(".lab-pin")!;
    const screen = pin.offsetHeight;
    const top = stage.getBoundingClientRect().top + scrollY;
    // The pinned runway: the section less the screen it leaves over.
    const pinned = stage.offsetHeight - screen;
    return { top, pinned, screen };
  });
  // Twice, so a wheel's smooth-scroll animation still running cannot carry the page on.
  for (let i = 0; i < 2; i += 1) {
    await tab.evaluate((y) => window.scrollTo({ top: y, behavior: "instant" }), at.top + at.pinned);
    await tab.waitForTimeout(400);
  }
  await tab.waitForFunction(() => {
    const f = window.__film;
    return !!f && Math.abs(f.t - f.target) < 1e-3;
  });
  const end = await tab.evaluate(() => ({
    chapter: window.__film?.chapter,
    u: window.__film?.u ?? 0,
    gap: document.querySelector("#pricing")!.getBoundingClientRect().top - innerHeight,
  }));
  // The story stands at the map hold's end (the tail starts here), the prices are next.
  expect(["map", "end"]).toContain(end.chapter);
  expect(Math.abs(end.u - at.pinned / at.screen)).toBeLessThan(0.01);
  expect(Math.abs(end.gap)).toBeLessThanOrEqual(2);
  await tab.evaluate((dy) => window.scrollBy({ top: dy, behavior: "instant" }), at.screen * 0.3);
  await expect(tab.locator("#pricing")).toBeInViewport();
}

test.describe("film scroll traces", () => {
  test.setTimeout(150_000);

  test("1440×900 trackpad: momentum flicks", async ({ page: tab }) => {
    await tab.setViewportSize({ width: 1440, height: 900 });
    const chapters = await traced(tab);
    await tab.mouse.move(720, 450);
    // A trackpad flick: small deltas at 60 Hz, decaying as momentum does (τ ≈ 0.35 s).
    const flick = async () => {
      for (let k = 0; k < 60; k += 1) {
        const dy = Math.round(70 * Math.exp(-(k / 60) / 0.35));
        if (dy < 1) break;
        await tab.mouse.wheel(0, dy);
        await tab.waitForTimeout(16);
      }
    };
    const trace = await drive(tab, 7.6, flick);
    await check("trackpad-1440x900", trace, chapters);
    await pricesAfterMap(tab);
  });

  test("1440×900 mouse wheel: fast notches", async ({ page: tab }) => {
    await tab.setViewportSize({ width: 1440, height: 900 });
    const chapters = await traced(tab);
    await tab.mouse.move(720, 450);
    const spin = async () => {
      for (let k = 0; k < 6; k += 1) {
        await tab.mouse.wheel(0, 100);
        await tab.waitForTimeout(50);
      }
    };
    const trace = await drive(tab, 7.6, spin);
    await check("wheel-1440x900", trace, chapters);
    await pricesAfterMap(tab);
  });

  test("390×844 touch: swipes with native fling", async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      deviceScaleFactor: 3,
      isMobile: true,
      hasTouch: true,
    });
    const tab = await context.newPage();
    try {
      const chapters = await traced(tab, "/offers/restoration/");
      const cdp = await context.newCDPSession(tab);
      // A thumb flick: a 400 px drag in 160 ms through the touch pipeline (Chromium scrolls
      // natively), then the momentum after the lift. Headless Chromium does not fling, so the
      // tail is iOS's: speed at the lift, decaying by UIScrollView's normal rate, 0.998 per ms.
      const swipe = async () => {
        await cdp.send("Input.dispatchTouchEvent", {
          type: "touchStart",
          touchPoints: [{ x: 195, y: 640 }],
        });
        for (let i = 1; i <= 10; i += 1) {
          await cdp.send("Input.dispatchTouchEvent", {
            type: "touchMove",
            touchPoints: [{ x: 195, y: 640 - i * 40 }],
          });
          await tab.waitForTimeout(16);
        }
        await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
        await tab.evaluate(
          (v0) =>
            new Promise<void>((done) => {
              let v = v0;
              let last = performance.now();
              const step = (now: number) => {
                const dt = now - last;
                last = now;
                window.scrollBy(0, v * dt);
                v *= Math.pow(0.998, dt);
                if (v > 0.02) requestAnimationFrame(step);
                else done();
              };
              requestAnimationFrame(step);
            }),
          1.5,
        );
      };
      // About 1.4 screens a flick, so the last one lands in the map hold or the tail.
      const trace = await drive(tab, 7.6, swipe);
      await check("touch-390x844", trace, chapters);
      // The tall crop, at no more than 2 device pixels per CSS pixel.
      expect(
        await tab.evaluate(() => document.querySelector<HTMLCanvasElement>("canvas.lab-gl")!.width),
      ).toBe(780);
      await pricesAfterMap(tab);
    } finally {
      await context.close();
    }
  });
});
