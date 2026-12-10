import { devices, expect, test } from "@playwright/test";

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
 * The restoration story hero, on the offer page and at the lab's old address: poster first,
 * WebGL after load, story progress driven by scroll input at a fixed pace.
 */
for (const path of ["/offers/restoration/", "/lab/hillside/"] as const) {
  test.describe(`story hero ${path}`, () => {
    test("paints the poster and headline, runs WebGL, and scroll input drives the story", async ({
      page: tab,
    }) => {
      await tab.route("**/api/v1/offers/**", (route) =>
        route.fulfill({ status: 202, json: { status: "received" } }),
      );
      await tab.goto(`${path}?tier=low`);
      await expect(tab.locator(".lab-poster img")).toBeVisible();
      await expect(tab.getByRole("heading", { level: 1 })).toHaveText("Rangehand works outdoors.");
      await tab.mouse.move(400, 300);
      await tab.mouse.wheel(0, 10);
      await tab.waitForFunction(
        () => {
          const state = (window as unknown as Lab).__lab?.state;
          return state === "live" || state === "error";
        },
        null,
        { timeout: 120_000 },
      );
      expect(await tab.evaluate(() => (window as unknown as Lab).__lab?.error ?? "")).toBe("");
      await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "live");
      const progress = () =>
        tab.evaluate(() => (window as unknown as Lab).__lab?.scene?.progress?.() ?? -1);
      // Forward while the wheel turns, back when it turns back.
      await tab.evaluate(() => (window as unknown as Lab).__lab?.scene?.debug?.("p=0.4"));
      await tab.waitForTimeout(1500);
      const start = await progress();
      for (let i = 0; i < 8; i += 1) await tab.mouse.wheel(0, 120);
      await expect.poll(progress).toBeGreaterThan(start + 0.01);
      const ahead = await progress();
      for (let i = 0; i < 8; i += 1) await tab.mouse.wheel(0, -120);
      await expect.poll(progress).toBeLessThan(ahead - 0.01);
      await tab.getByRole("button", { name: "Pause animation" }).click();
      await expect(tab.getByRole("button", { name: "Play animation" })).toBeVisible();
    });

    test("reduced motion keeps the still poster and loads no 3D", async ({ browser }) => {
      const context = await browser.newContext({ reducedMotion: "reduce" });
      const tab = await context.newPage();
      const chunks: string[] = [];
      tab.on("request", (request) => {
        if (/restorationScene|story\.ts|story-.*\.js|three/.test(request.url()))
          chunks.push(request.url());
      });
      await tab.goto(path);
      await tab.mouse.wheel(0, 200);
      await tab.waitForTimeout(1500);
      await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "still");
      await expect(tab.locator(".lab-poster img")).toBeVisible();
      expect(chunks).toEqual([]);
      await context.close();
    });

    test("without WebGL the poster stays and the reservation form is on the page", async ({
      browser,
    }) => {
      const context = await browser.newContext();
      await context.addInitScript({
        content: `{const g=HTMLCanvasElement.prototype.getContext;HTMLCanvasElement.prototype.getContext=function(t,...r){return String(t).startsWith("webgl")?null:g.call(this,t,...r)}}`,
      });
      const tab = await context.newPage();
      await tab.goto(`${path}?ref=lab_test`);
      await tab.mouse.wheel(0, 10);
      await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "none");
      await expect(tab.locator(".lab-poster img")).toBeVisible();
      await expect(tab.getByRole("link", { name: "Reserve", exact: true })).toHaveAttribute(
        "href",
        "#reserve",
      );
      await expect(tab.getByRole("form", { name: "Reserve a 2027 slot" })).toBeAttached();
      await context.close();
    });
  });
}

test("hillside preserves resolution with iPhone device hints", async ({ browser }) => {
  test.setTimeout(150_000);
  const context = await browser.newContext({
    ...devices["iPhone 15"],
    reducedMotion: "no-preference",
  });
  try {
    await context.addInitScript(() => {
      Object.defineProperty(navigator, "hardwareConcurrency", { get: () => 4 });
    });
    const tab = await context.newPage();
    await tab.goto("/lab/hillside/");
    await tab.locator("canvas.lab-gl").dispatchEvent("touchstart");
    await tab.waitForFunction(
      () => {
        const lab = (window as unknown as Lab).__lab;
        return lab?.state === "live" || lab?.state === "error" || lab?.state === "none";
      },
      null,
      { timeout: 120_000 },
    );
    expect(await tab.evaluate(() => (window as unknown as Lab).__lab?.error ?? "")).toBe("");
    await expect(tab.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "live");
    const quality = await tab.evaluate(() => {
      const stage = (window as unknown as Lab).__labStage;
      if (!stage) throw new Error("Missing dev stage hook");
      const gl = stage.renderer.getContext();
      const info = gl.getExtension("WEBGL_debug_renderer_info");
      return {
        tier: stage.tier,
        dpr: stage.renderer.getPixelRatio(),
        gpu: String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)),
        cores: navigator.hardwareConcurrency,
      };
    });
    test.info().annotations.push({ type: "lab-quality", description: JSON.stringify(quality) });
    expect(quality.cores).toBe(4);
    expect(quality.dpr).toBeGreaterThanOrEqual(1);
    // Emulation retains the host GPU (normally SwiftShader), so only a known Apple GPU
    // can exercise the iPhone hardware assertion. Pure tier tests cover it on every host.
    if (/Apple GPU/i.test(quality.gpu) && !/swiftshader|software/i.test(quality.gpu)) {
      expect(quality.tier).not.toBe("low");
    }
  } finally {
    await context.close();
  }
});
