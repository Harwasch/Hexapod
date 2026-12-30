import { expect, test } from "@playwright/test";
import { deviceScaleFactor, place, progress, shot } from "./clarityFixture";
import { seekTo } from "./timelineAxis";

test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor, trace: "off" });

const MIN = 60000;

test("a recording scan says Live only while its phone sends, else Waiting for phone", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { state } = await place(page, { track: true });
  state.lastChangeAt = new Date().toISOString();
  await page.goto("/scene.html#" + state.scene.id);
  await expect(page.locator(".scan-status")).toHaveCount(0);
  const status = page.locator(".return-place");
  await expect(status).toHaveText("Live");
  await expect(status.locator("i.pulse")).toHaveCount(1);
  const dot = status.locator("i.pulse");
  await expect(dot).toHaveCSS("background-color", "rgb(63, 208, 201)");
  // The live ring must not repaint a shadow on every animation frame.
  const ring = () => dot.evaluate((el) => getComputedStyle(el, "::after").animationName);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(dot).toHaveCSS("animation-name", "none");
  await expect.poll(ring).toBe("pulse");
  const stage = page.locator(".stage");
  await stage.evaluate((el) => el.toggleAttribute("data-awaiting-photo", true));
  await expect.poll(ring).toBe("none");
  await expect(stage).toHaveCSS("transition-duration", "0s");
  await expect(dot).toBeVisible();
  await stage.evaluate((el) => el.removeAttribute("data-awaiting-photo"));
  await expect.poll(ring).toBe("pulse");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(ring).toBe("none");
  await expect(page.locator("html")).toHaveCSS("background-color", "rgb(14, 15, 15)");
  await expect(status).toHaveCSS("font-family", /Instrument Sans/);
  expect(
    await page.evaluate(
      async () => (await document.fonts.load('500 15px "Instrument Sans"')).length,
    ),
  ).toBeGreaterThan(0);
  // The timeline's handle pulses with it.
  await expect(page.locator(".knob")).toHaveAttribute("data-arriving", "true");
  await shot(page, "live");
  expect(errors).toEqual([]);
});

test("no phone in the room reads Waiting for phone, not No sensors", async ({ page }) => {
  const { state } = await place(page);
  await page.goto("/scene.html#" + state.scene.id);
  const status = page.locator(".scan-status");
  await expect(status).toHaveAttribute("data-step", "waiting");
  await expect(status).toHaveText("Waiting for phone");
  await expect(page.getByText("No sensors")).toHaveCount(0);
});

test("after Stop one word follows the build; failures are words", async ({ page }) => {
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { state } = await place(page, { stopped: true });
  state.progress = progress("uploading", 0.42);
  await page.goto("/scene.html#" + state.scene.id);
  const status = page.locator(".scan-status");
  await expect(status).toHaveAttribute("data-step", "uploading");
  await expect(status).toHaveText("Uploading");
  await expect(status).toHaveAccessibleName("Uploading 42%");
  await expect(status.locator(".scan-meter i")).toHaveCSS(
    "transform",
    "matrix(0.42, 0, 0, 1, 0, 0)",
  );
  const more = page.getByRole("button", { name: "Scan more" });
  await expect(more).toBeVisible();
  for (const [width, height] of [
    [390, 844],
    [844, 390],
    [1440, 900],
  ] as const) {
    await page.setViewportSize({ width, height });
    await expect
      .poll(async () => {
        const word = await status.boundingBox();
        const button = await more.boundingBox();
        if (!word || !button || button.height < 44 || word.x < 0 || button.x + button.width > width)
          return false;
        if (width > 950) {
          const name = await page.locator(".room-head h1").boundingBox();
          return (
            !!name &&
            name.x + name.width <= word.x &&
            word.x + word.width <= button.x &&
            Math.abs(word.y + word.height / 2 - button.y - button.height / 2) < 1
          );
        }
        const dock = await page.locator(".room-controls").boundingBox();
        const line = await page.locator(".line-dock").boundingBox();
        return (
          !!dock &&
          !!line &&
          word.y + word.height <= line.y &&
          line.y + line.height <= button.y &&
          Math.abs(button.x + button.width / 2 - dock.x - dock.width / 2) < 1
        );
      })
      .toBe(true);
  }
  await more.click();
  await expect(page.getByRole("dialog", { name: "Add device" })).toBeVisible();
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Improve", exact: true }).click();
  await expect(page.getByRole("button", { name: /Improve an area/ })).toHaveCount(0);
  expect(state.reads.some((path) => path.endsWith("/improve-options"))).toBe(false);
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  // No quality choice and nothing to improve while it builds.
  await expect(page.getByRole("button", { name: /^(Fast|High|Max)/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Improve/ })).toHaveCount(0);
  await shot(page, "uploading");
  state.progress = progress("aligning", null);
  await expect(status).toHaveText("Aligning");
  await expect(status.locator(".scan-meter")).toHaveCount(0);
  state.progress = progress("meshing", 0.5, {
    stages: ["aligning", "first", "final"],
    stage: "final",
    stageFraction: 0.3,
    remainingS: 290,
    pace: "running",
  });
  await expect(status).toHaveText("Building");
  await expect(status).toHaveAccessibleName("Final model 30% · 5\u00a0min\u00a0left");
  await expect(status).toHaveAccessibleDescription("Aligning photos, First model, Final model");
  await shot(page, "processing");
  state.progress = progress("failed", null, { failedStep: "meshing", error: "Too few photos" });
  await expect(status).toHaveAttribute("data-step", "failed");
  await expect(status).toHaveText("Scan failed");
  await expect(status).toHaveAccessibleDescription("Mesh failed");
  const again = page.getByRole("button", { name: "Scan again" });
  await expect(again).toBeVisible();
  await shot(page, "failed");
  await again.click();
  await expect(page.getByRole("dialog", { name: "Add device" })).toBeVisible();
  // Finished: polling stops.
  const reads = () => state.reads.filter((p) => p.endsWith("/progress")).length;
  const settled = reads();
  await page.waitForTimeout(4500);
  expect(reads()).toBe(settled);
  expect(errors).toEqual([]);
});

test("Ready offers Improve: priced options, a focus area, then the bar follows the job", async ({
  page,
}) => {
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { state } = await place(page, { stopped: true });
  state.progress = progress("texturing", 0.8);
  await page.goto("/scene.html#" + state.scene.id);
  const status = page.locator(".scan-status");
  await expect(status).toHaveAccessibleName("Final model 80%");
  state.progress = progress("ready");
  await expect(status).toHaveAttribute("data-step", "ready");
  await expect(status).toHaveText("Ready");
  await shot(page, "ready");
  await page.getByRole("button", { name: "Place menu" }).click();
  const expert = page.getByRole("switch", { name: "Expert" });
  await expert.click();
  const region = page.getByRole("region", { name: "Improve scan" });
  await expect(
    page
      .getByRole("group", { name: "Expert", exact: true })
      .getByRole("button", { name: "Improve", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("group", { name: "Expert", exact: true })
    .getByRole("button", { name: "Improve", exact: true })
    .click();
  const panel = region.getByRole("group", { name: "Improve" });
  await expect(panel.getByRole("button")).toHaveText([
    "More detail$1–325 min",
    "Sharper texture$0.5–1.512 min",
    "Improve an area$1–430 min",
  ]);
  await panel.getByRole("button", { name: /Improve an area/ }).click();
  await expect(panel.getByRole("group", { name: "Radius" }).getByRole("button")).toHaveText([
    "1 m",
    "2 m",
    "4 m",
  ]);
  await shot(page, "make-it-better");
  await panel.getByRole("button", { name: "2 m", exact: true }).click();
  await expect(panel).toBeHidden();
  const post = state.calls.find((c) => c.path.endsWith("/improve"));
  expect(post?.method).toBe("POST");
  // The view's orbit centre, in scene metres.
  expect(post?.body).toEqual({ option: "area", focus: { center: [0, 0.9, 0], radiusM: 2 } });
  await expect(status).toHaveAttribute("data-step", "aligning");
  await expect(status).toHaveAccessibleName("Aligning photos");
  // The dock returns, but buying another improvement must wait for this one.
  await expect(page.getByRole("group", { name: "Expert", exact: true })).toBeVisible();
  await expect(region.getByRole("switch", { name: "Keep improving" })).toBeVisible();
  await expect(panel).toHaveCount(0);
  await expect(status.locator(".scan-meter")).toHaveCount(0);
  state.progress = {
    ...state.progress,
    improve: progress("meshing", 0.5, { stage: "final", stageFraction: 0.3 }),
  };
  await expect(status).toHaveAccessibleName("Final model 30%");
  await expect(status.locator(".scan-meter i")).toHaveCSS(
    "transform",
    "matrix(0.3, 0, 0, 1, 0, 0)",
  );
  await expect(panel).toHaveCount(0);
  state.progress = { ...state.progress, improve: progress("ready") };
  await expect(status).toHaveText("Ready");
  await page.getByRole("button", { name: "Place menu" }).click();
  await expect(region.getByRole("button", { name: /Improve/ })).toBeVisible();
  expect(errors).toEqual([]);
});

test("quiet time takes no room on the timeline, and Play goes straight past it", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const { state, now } = await place(page, { stopped: true });
  await page.goto("/scene.html#" + state.scene.id);
  const track = page.locator(".track");
  // Two scans, 10 and 8 minutes, with 40 quiet minutes between and 2 after.
  await expect(track).toHaveAttribute("data-spans", "2");
  await expect(page.locator(".knob")).toHaveAttribute("data-arriving", "false");
  const [first, second, ...more] = JSON.parse(
    (await track.getAttribute("data-axis")) ?? "[]",
  ) as number[][];
  expect(more).toEqual([]);
  expect([first![2], second![3]]).toEqual([0, 1]);
  expect(second![2]! - first![3]!).toBeCloseTo(0.005);
  await shot(page, "timeline-gap");
  const stage = page.locator(".stage");
  await seekTo(page, now - 50 * MIN - 500);
  await expect
    .poll(async () => Number(await stage.getAttribute("data-at")))
    .toBeLessThan(now - 50 * MIN);
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect
    .poll(async () => Number(await stage.getAttribute("data-at")), { timeout: 10000 })
    .toBeGreaterThanOrEqual(now - 10 * MIN);
  expect(errors).toEqual([]);
});

test("a guest can open Report and the policies over the phone pairing screen", async ({ page }) => {
  const { state } = await place(page);
  const scene = { ...state.scene, version: 0, scanId: null };
  await page.addInitScript(
    (placeId) =>
      localStorage.setItem(
        "worldops.guest",
        JSON.stringify({ placeId, key: "fixture", until: Date.now() + 60000 }),
      ),
    scene.id,
  );
  await page.route("**/api/v1/scenes/*/snapshot", (r) =>
    r.fulfill({ json: { scene, sensors: [], elements: [], events: [], scans: [] } }),
  );
  await page.route("**/api/v1/scenes/*/sensors", (r) => r.fulfill({ json: [] }));
  await page.route("**/link", (r) => r.fulfill({ status: 503 }));
  await page.goto("/scene.html#" + scene.id);
  await expect(page.locator(".guest-code")).toBeVisible();
  await page.getByRole("button", { name: "Account" }).click();
  for (const name of ["Privacy", "Terms", "Report"])
    await expect(page.getByRole("link", { name })).toBeInViewport();
  await expect(page.getByRole("link", { name: "Report" })).toHaveAttribute(
    "href",
    new RegExp("place=" + scene.id + "$"),
  );
});

test("a busy GPU keeps the last scan on screen until the next draw", async ({ page }) => {
  const { state } = await place(page, { stopped: true });
  state.progress = progress("uploading", 0.42);
  await page.goto("/scene.html#" + state.scene.id);
  await expect(page.locator(".scan-status")).toHaveText("Uploading");
  const canvas = page.locator(".stage canvas");
  await expect
    .poll(() => canvas.evaluate((c) => c instanceof HTMLCanvasElement && c.width === c.clientWidth))
    .toBe(true);
  const held = await canvas.evaluate(async (node) => {
    const canvas = node as HTMLCanvasElement;
    const gl = canvas.getContext("webgl2")!;
    const wait = gl.clientWaitSync.bind(gl);
    const frame = window.requestAnimationFrame.bind(window);
    const before = canvas.width;
    let checks = 0;
    // A pending GPU fence over a sequence of slow frames. Changing either
    // dimension clears WebGL even when no new pixels can be drawn yet.
    let tick = performance.now() + 1000;
    window.requestAnimationFrame = (callback) => frame(() => callback((tick += 50)));
    gl.clientWaitSync = () => {
      checks++;
      return gl.TIMEOUT_EXPIRED;
    };
    try {
      const { sceneBench } = window as unknown as {
        sceneBench: { look: (eye: number[], at: number[]) => void };
      };
      sceneBench.look([5, 4, 5], [0, 1, 0]);
      for (let i = 0; i < 12 && checks < 4; i++) await new Promise((resolve) => frame(resolve));
      return { checks, before, after: canvas.width };
    } finally {
      gl.clientWaitSync = wait;
      window.requestAnimationFrame = frame;
    }
  });
  expect(held.checks).toBeGreaterThanOrEqual(4);
  expect(held.after).toBe(held.before);
});

test("Walls stays centred over a guest scan", async ({ page }) => {
  const { state } = await place(page);
  const { scene } = state;
  await page.addInitScript(
    (placeId) =>
      localStorage.setItem(
        "worldops.guest",
        JSON.stringify({ placeId, key: "fixture", until: Date.now() + 60000 }),
      ),
    scene.id,
  );
  const surface = {
    layer: "mesh",
    class: "chunk",
    version: 1,
    id: "mesh:fixture:1",
    pose: [0, 0, 0, 0, 0, 0, 1],
    bounds: [0, 0, 0, 1, 1, 1],
  };
  await page.route("**/api/v1/scenes/*/snapshot", (r) =>
    r.fulfill({ json: { scene, sensors: [], elements: [surface], events: [], scans: [] } }),
  );
  await page.goto("/scene.html#" + scene.id);
  const walls = page.getByRole("switch", { name: "Show walls", checked: false });
  await expect(walls).toBeVisible();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 844 });
    const button = (await walls.boundingBox())!;
    const icon = (await walls.locator("svg").boundingBox())!;
    expect(Math.abs(icon.x + icon.width / 2 - button.x - button.width / 2)).toBeLessThan(1);
  }
});

for (const access of ["owner", "browser", "visitor"] as const) {
  test("place menu ends with one row of policies for " + access, async ({ page }) => {
    const { state } = await place(page, { browser: access === "browser" });
    const { id } = state.scene;
    await page.addInitScript(
      ({ access, id }) => {
        if (access === "visitor")
          localStorage.setItem(
            "worldops.guest",
            JSON.stringify({ placeId: id, key: "fixture", until: Date.now() + 60000 }),
          );
      },
      { access, id },
    );
    await page.goto("/scene.html#" + id);
    const menu = page.getByRole("button", { name: "Place menu" });
    for (const [width, height] of [
      [390, 844],
      [1440, 900],
    ] as const) {
      await page.setViewportSize({ width, height });
      await menu.click();
      if (access === "browser")
        await expect(page.getByRole("button", { name: "Delete place" })).toHaveCount(0);
      const links = page.getByRole("link", { name: /^(Report|Privacy|Terms)$/ });
      await expect(links).toHaveText(["Report", "Privacy", "Terms"]);
      await expect(links.first()).toHaveAttribute(
        "href",
        new RegExp("/report\\?place=" + id + "$"),
      );
      const boxes = await links.evaluateAll((nodes) =>
        nodes.map((node) => {
          const { y, width, height } = node.getBoundingClientRect();
          return { y, width, height };
        }),
      );
      expect(new Set(boxes.map((b) => b.y)).size).toBe(1);
      for (const b of boxes) expect(Math.min(b.width, b.height)).toBeGreaterThanOrEqual(44);
      await expect(links.last()).toBeInViewport({ ratio: 1 });
      await page.keyboard.press("Escape");
      await expect(menu).toBeFocused();
    }
  });
}

test("the details X closes the live picture in one press", async ({ page }) => {
  const { state } = await place(page, { track: true });
  await page.goto("/scene.html#" + state.scene.id);
  await page.locator(".camera-open").click();
  const dialog = page.getByRole("dialog", { name: "Camera", exact: true });
  await expect(dialog.locator("[data-enlarged]")).toBeVisible();
  await dialog.getByRole("button", { name: "Sensor details" }).click();
  await expect(dialog.locator(".sensor-detail")).toBeVisible();
  await dialog.getByRole("button", { name: "Close panel" }).click();
  await expect(dialog).toBeHidden();
});

test("Play closes a camera without replay and keeps an unsaved adjustment", async ({ page }) => {
  const { state, sensor } = await place(page, { stopped: true });
  sensor.kind = "camera";
  await page.goto("/scene.html#" + state.scene.id);
  const open = page.locator(".camera-open");
  await open.click();
  await page.getByText("Adjust camera").click();
  const canvas = page.locator(".stage canvas[data-placing]");
  await expect(canvas).toBeVisible();
  const box = (await canvas.boundingBox())!;
  const x = box.x + box.width / 2,
    y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 50, y + 20, { steps: 4 });
  await page.mouse.up();
  const save = page.getByText("Save pose");
  await expect(save).toBeEnabled();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect(page.locator(".stage")).not.toHaveAttribute("data-at", "now");
  await expect(page.getByRole("dialog", { name: "Camera", exact: true })).toBeHidden();
  await page.getByRole("slider", { name: "Time", exact: true }).press("End");
  await expect(page.locator(".stage")).toHaveAttribute("data-at", "now");
  await open.click();
  await expect(save).toBeEnabled();
  await page.getByText("Cancel", { exact: true }).click();
  await page.getByText("Adjust camera").click();
  await expect(save).toBeDisabled();
});

test("a place without cameras offers Camera at the top of the column", async ({ page }) => {
  const { state, scans } = await place(page, { stopped: true });
  await page.route("**/snapshot*", (route) =>
    route.fulfill({ json: { scene: state.scene, sensors: [], elements: [], events: [], scans } }),
  );
  await page.route("**/sensors", (route) => route.fulfill({ json: [] }));
  await page.goto("/scene.html#" + state.scene.id);
  const button = page.locator(".camera-list .add-device");
  await expect(button).toBeVisible();
  await expect(page.locator(".camera-open")).toHaveCount(0);
  const head = (await page.locator(".room-head").boundingBox())!;
  const box = (await button.boundingBox())!;
  expect(box.y - head.y - head.height).toBeGreaterThanOrEqual(0);
  expect(box.y - head.y - head.height).toBeLessThan(32);
  expect(box.x + box.width).toBeCloseTo(head.x + head.width, 0);
});
