import { encode } from "@twin/live";
import { expect, test, type Page } from "@playwright/test";
import { place, progress } from "./clarityFixture";

test.use({ trace: "off", hasTouch: true });
const sizes = [
  [360, 600],
  [390, 663],
  [393, 852],
  [844, 390],
  [820, 1106],
] as const;

async function checkLayout(page: Page, extra: string[]) {
  const selectors = [
    "header a",
    "header h1",
    ".place-menu",
    ".scan-status",
    ".reset",
    ".cutaway",
    ".scale",
    "nav",
    ".devices-open",
    ".line-grip",
    ".track",
    ".line-show",
    ...extra,
  ];
  const issues = await page.evaluate((selectors) => {
    const issues: string[] = [];
    const boxes = selectors.map((selector) => {
      const rect = document.querySelector(selector)?.getBoundingClientRect();
      if (
        !rect?.width ||
        !rect.height ||
        rect.left < 0 ||
        rect.top < 0 ||
        rect.right > innerWidth ||
        rect.bottom > innerHeight
      )
        issues.push("Missing or clipped " + selector + " " + JSON.stringify(rect));
      return rect;
    });
    boxes.forEach((a, i) => {
      boxes.forEach((b, j) => {
        if (
          i < j &&
          a &&
          b &&
          a.right > b.left &&
          a.left < b.right &&
          a.bottom > b.top &&
          a.top < b.bottom
        )
          issues.push(selectors[i]! + " overlaps " + selectors[j]!);
      });
    });
    // The knob and the event dots have separate hit areas within the touchable strip.
    for (const e of document.querySelectorAll("button, header a")) {
      if (!e.checkVisibility() || e.closest(".track")) continue;
      const r = e.getBoundingClientRect();
      if (r.width < 44 || r.height < 44) issues.push("Small " + (e.ariaLabel ?? e.textContent));
    }
    const mark = document.querySelector(".mark")?.getBoundingClientRect();
    const dock = document.querySelector(".line-dock")!.getBoundingClientRect();
    if (mark && mark.top < dock.top + 5) issues.push("Mark touches timeline edge");
    const stage = document.querySelector(".stage")!.getBoundingClientRect();
    if (stage.height < innerHeight - 120 || stage.width !== innerWidth)
      issues.push("Stage lost space");
    if (
      document.documentElement.scrollWidth > innerWidth ||
      document.documentElement.scrollHeight > innerHeight
    )
      issues.push(
        "Page overflow " +
          String(document.documentElement.scrollWidth) +
          "x" +
          String(document.documentElement.scrollHeight),
      );
    return issues;
  }, selectors);
  expect(issues).toEqual([]);
}

for (const mode of ["live", "stopped", "simulator"]) {
  test(mode + " keeps the model, timeline and tools clear at every size", async ({ page }) => {
    const track = mode === "live";
    await page.setViewportSize({ width: 360, height: 600 });
    const { state } = await place(page, { track, stopped: !track });
    if (!track) state.progress = progress("ready");
    await page.route("**/api/v1/scenes/*/agent", (route) =>
      route.fulfill({ json: { versions: [{ version: 1 }], tasks: [], steps: [] } }),
    );
    await page.goto("/scene.html#" + state.scene.id);
    await expect(page.locator(".scan-status")).toHaveAttribute(
      "data-step",
      track ? "live" : "ready",
    );
    if (mode === "simulator") await page.locator("nav").getByText("Simulator").tap();
    const extra = track ? [".camera-open"] : [".after-stop"];
    await expect(page.locator(extra[0]!)).toBeVisible();
    await expect(page.locator(".mark").first()).toBeVisible();
    for (const [width, height] of sizes)
      await test.step(String(width) + " × " + String(height), async () => {
        await page.setViewportSize({ width, height });
        await checkLayout(page, extra);
        const dock = page.locator(".line-dock");
        expect((await dock.boundingBox())!.height).toBeLessThanOrEqual(60);
        await page.getByRole("button", { name: "Expand timeline" }).tap();
        await expect(page.locator(".line-name").first()).toHaveCSS("opacity", "1");
        await checkLayout(page, extra);
        await page.getByRole("button", { name: "Shrink timeline" }).tap();
        await expect.poll(async () => (await dock.boundingBox())!.height).toBeLessThanOrEqual(60);
      });
    await page.getByRole("button", { name: "Cutaway" }).tap();
    await expect(page.locator(".stage")).toHaveAttribute("data-cutaway", "true");
    await page.getByRole("button", { name: "Reset camera" }).tap();
    const open = page.locator(".devices-open");
    await expect(open).toHaveText("1");
    if (track) {
      const picture = page.getByRole("button", { name: "Enlarge iPhone" });
      const video = page.locator("video");
      const original = await video.elementHandle();
      const width = (await video.boundingBox())!.width;
      await picture.tap();
      await expect(page.getByRole("dialog", { name: "Devices" })).toBeVisible();
      expect((await video.boundingBox())!.width).toBeGreaterThan(width);
      await page.getByRole("button", { name: "Sensor details" }).tap();
      await expect(page.locator(".levels")).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(picture).toBeFocused();
      await expect(video).toHaveCount(1);
      expect(await video.evaluate((node, first) => node === first, original)).toBe(true);
    } else {
      await expect(page.locator(".offline-device")).toBeHidden();
      await open.tap();
      const panel = page.getByRole("dialog", { name: /devices/i });
      await expect(panel).toHaveAttribute("aria-modal", "true");
      const handle = panel.getByRole("button", { name: "Close panel" });
      await expect(handle).toBeFocused();
      await page.keyboard.press("Shift+Tab");
      await expect(panel.getByRole("button", { name: "Sensor details" })).toBeFocused();
      await page.keyboard.press("Tab");
      await expect(handle).toBeFocused();
      await expect(panel.getByRole("button", { name: "Device", exact: true })).toBeVisible();
      await expect(panel.locator(".offline-device")).toBeVisible();
      if (mode === "simulator")
        await expect(panel.getByRole("region", { name: "Model agent" })).toBeVisible();
      await handle.tap();
      await expect(open).toBeFocused();
      await open.tap();
      await page.touchscreen.tap(12, 12);
      await expect(open).toBeFocused();
    }
  });
}

test("the sheet opens the phone code and scrolls a tall roster inside it", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 663 });
  const { state, sensor } = await place(page);
  const sensors = Array.from({ length: 12 }, (_, i) => ({
    ...sensor,
    id: crypto.randomUUID(),
    name: "Phone " + String(i),
  }));
  await page.route("**/api/v1/scenes/*/snapshot", (r) =>
    r.fulfill({ json: { scene: state.scene, sensors, elements: [], events: [] } }),
  );
  await page.route("**/api/v1/scenes/*/sensors", (r) => r.fulfill({ json: sensors }));
  await page.route("**/api/v1/places/*/browser-camera", (r) =>
    r.fulfill({ status: 404, json: {} }),
  );
  await page.route("**/api/v1/places/*/pairing", (r) =>
    r.fulfill({
      json: {
        placeId: state.scene.id,
        code: "1234-5678",
        qrSvg: "<svg/>",
        expiresAt: new Date(Date.now() + 60000).toISOString(),
      },
    }),
  );
  await page.goto("/scene.html#" + state.scene.id);
  await page.locator(".devices-open").tap();
  await page.locator(".add-device").tap();
  await expect(page.getByTestId("pair-code")).toHaveText("1234-5678");
  await page.getByRole("button", { name: "Close", exact: true }).tap();
  const sheet = page.getByRole("dialog", { name: "Devices" });
  await expect(sheet).toBeVisible();
  await expect(page.locator("html")).toHaveCSS("overflow", "hidden");
  await sheet.locator("article").last().scrollIntoViewIfNeeded();
  expect(await sheet.locator("aside").evaluate((node) => node.scrollTop)).toBeGreaterThan(0);
  await sheet.getByRole("button", { name: "Close panel" }).tap();
  await expect(page.locator(".devices-open")).toBeFocused();
});

// A sideways 4:3 phone buffer and a player that retains its final frame on detach.
async function phoneTracks(page: Page, ids: string[], delayed = false) {
  const s = Math.SQRT1_2;
  const pose = Array.from(
    new Uint8Array(encode({ kind: "pose", ms: Date.now(), values: [0, 1, 1, 0, 0, -s, s] })),
  );
  await page.route(/\/livekit-client\.js(\?|$)/, (r) =>
    r.fulfill({
      contentType: "text/javascript",
      body: `
    export const RoomEvent=new Proxy({},{get:(_,key)=>key}),Track={Kind:{Video:"video"}}
    export class Room {
      callbacks={}
      remoteParticipants=new Map()
      localParticipant={publishData:async()=>{}}
      on(key,fn){this.callbacks[key]=fn}
      async connect(){
        if (${String(delayed)}) addEventListener("send-video",()=>this.send(),{once:true})
        else this.send()
      }
      send(){
        for (const id of ${JSON.stringify(ids)}){
          const person={identity:"sensor:"+id}
          this.remoteParticipants.set(person.identity,person)
          const canvas=document.createElement("canvas")
          canvas.width=480;canvas.height=360
          const ctx=canvas.getContext("2d")
          const stream=canvas.captureStream(8)
          const track={kind:"video",attach:v=>{v.srcObject=stream},detach:()=>{},getRTCStatsReport:async()=>new Map()}
          this.callbacks.TrackSubscribed(track,null,person)
          this.callbacks.DataReceived(new Uint8Array(${JSON.stringify(pose)}),person,null,"pose")
          setInterval(()=>ctx.fillRect(0,0,1,1),150)
          if(id===${JSON.stringify(ids[0])})addEventListener("drop-first",()=>this.callbacks.TrackUnsubscribed(track,null,person))
        }
      }
      async disconnect(){}
    }`,
    }),
  );
}

test("losing a track clears its picture without replacing the mounted video", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 663 });
  const { state, sensor } = await place(page);
  await phoneTracks(page, [sensor.id]);
  await page.goto("/scene.html#" + state.scene.id);
  const video = page.locator("video");
  await expect(video).toBeVisible();
  const original = await video.elementHandle();
  await page.locator(".camera-open").tap();
  await page.evaluate(() => window.dispatchEvent(new Event("drop-first")));
  await expect(page.locator(".offline-device")).toHaveCount(1);
  await expect(page.locator(".offline-device")).toBeVisible();
  await expect(video).toBeHidden();
  await expect(video).toHaveJSProperty("srcObject", null);
  expect(await video.evaluate((node, first) => node === first, original)).toBe(true);
});

test("a new place shows one start action before any tap, then yields to the first phone", async ({
  page,
}) => {
  const { state, sensor } = await place(page);
  state.scene.version = 0;
  await phoneTracks(page, [sensor.id], true);
  const sensors: (typeof sensor)[] = [];
  await page.route("**/api/v1/scenes/*/snapshot", (r) =>
    r.fulfill({ json: { scene: state.scene, sensors, elements: [], events: [] } }),
  );
  await page.route("**/api/v1/scenes/*/sensors", (r) => r.fulfill({ json: sensors }));
  await page.route("**/api/v1/places/*/browser-camera", (r) =>
    r.fulfill({ json: { test: false } }),
  );
  let codes = 0;
  await page.route("**/api/v1/places/*/browser-camera/link", (r) => {
    codes++;
    return r.fulfill({
      json: {
        code: "1234-5678",
        qrSvg:
          '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M1 1h3v3H1zM6 1h3v3H6zM1 6h3v3H1z"/></svg>',
        expiresAt: new Date(Date.now() + 600000).toISOString(),
      },
    });
  });
  await page.setViewportSize({ width: 390, height: 663 });
  await page.goto("/scene.html#" + state.scene.id);
  const start = page.getByRole("link", { name: "This device" });
  await expect(start).toBeInViewport({ ratio: 1 });
  await expect(start).toHaveAttribute("href", "camera.html#" + state.scene.id);
  await expect(page.locator(".devices-open")).toBeHidden();
  await expect(page.getByTestId("phone-qr")).toBeHidden();
  await start.tap({ trial: true });
  await page.setViewportSize({ width: 820, height: 1106 });
  await expect(page.getByTestId("phone-qr")).toBeInViewport({ ratio: 1 });
  await expect(page.getByTestId("pair-code")).toHaveText("1234-5678");
  await expect(page.locator(".first-device")).toHaveCount(1);
  expect(codes).toBe(1);
  sensors.push(sensor);
  await page.evaluate(() => window.dispatchEvent(new Event("send-video")));
  await expect(page.locator(".camera-open")).toBeVisible();
  await expect(page.locator(".first-device")).toHaveCount(0);
  await expect(page.locator(".devices-open")).toHaveText("1");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("the second live phone stays in place and playing as the first drops out", async ({
  page,
}) => {
  const { state, sensor } = await place(page);
  const sensors = [
    sensor,
    { ...sensor, id: crypto.randomUUID(), name: "Studio phone" },
    { ...sensor, id: crypto.randomUUID(), name: "Workshop" },
  ];
  await page.route("**/api/v1/scenes/*/snapshot", (r) =>
    r.fulfill({ json: { scene: state.scene, sensors, elements: [], events: [] } }),
  );
  await page.route("**/api/v1/scenes/*/sensors", (r) => r.fulfill({ json: sensors }));
  await phoneTracks(
    page,
    sensors.slice(0, 2).map((row) => row.id),
  );
  await page.setViewportSize({ width: 390, height: 663 });
  await page.goto("/scene.html#" + state.scene.id);
  await expect(page.locator(".camera-open")).toHaveAccessibleName("Enlarge iPhone");
  const video = page.locator('[data-sensor="Studio phone"] video');
  const player = await video.elementHandle();
  await expect(video).toHaveJSProperty("paused", false);
  const count = page.locator(".devices-open");
  await expect(count).toHaveText("2/3");
  const time = await video.evaluate((v) => (v as HTMLVideoElement).currentTime);
  await page.evaluate(() => window.dispatchEvent(new Event("drop-first")));
  await expect(page.locator(".camera-open")).toHaveAccessibleName("Enlarge Studio phone");
  await expect(page.locator("article .device-name")).toHaveText(
    sensors.map((row) => row.name),
    { timeout: 2000 },
  );
  expect(await video.evaluate((node, original) => node === original, player)).toBe(true);
  await expect(video).toHaveJSProperty("paused", false);
  await expect
    .poll(() => video.evaluate((v) => (v as HTMLVideoElement).currentTime))
    .toBeGreaterThan(time);
  await expect(count).toHaveText("1/3");
  await expect(count).toHaveAccessibleName(/1 live/);
  const picture = page.locator("[data-picture] .preview");
  await expect(picture).toHaveAttribute("data-rotation", "90");
  for (const [width, height] of [
    [390, 663],
    [844, 390],
    [820, 1106],
  ] as const) {
    await page.setViewportSize({ width, height });
    await expect(picture).toBeInViewport({ ratio: 1 });
    const label = page.locator(".camera-open small");
    await expect(label).toBeInViewport({ ratio: 1 });
    const frame = await picture.boundingBox();
    expect((await label.boundingBox())!.y).toBeGreaterThanOrEqual(frame!.y + frame!.height);
    await label.tap();
    await expect(page.locator(".device-sheet[role]")).toBeVisible();
    await expect(page.locator(".offline-device")).toHaveCount(2);
    await expect(picture).toBeInViewport({ ratio: 1 });
    const box = await picture.boundingBox();
    expect(Math.round((box!.width * 4) / 3)).toBe(Math.round(box!.height));
    await page.keyboard.press("Escape");
    await expect(video).toHaveJSProperty("paused", false);
  }
});

test("a growing scan fits until the owner takes the camera, even across rotation", async ({
  page,
}) => {
  const { state } = await place(page, { track: true });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 390, height: 663 });
  await page.goto("/scene.html#" + state.scene.id);
  await expect(page.locator(".camera-open")).toBeVisible();
  const scale = page.locator(".scale");
  const visibleWidth = () =>
    scale.evaluate((node) => {
      const [n, unit] = node.textContent.trim().split(" ");
      return (
        (innerWidth * Number(n) * (unit === "cm" ? 0.01 : 1)) /
        node.querySelector("span")!.getBoundingClientRect().width
      );
    });
  const grow = (version: number, width: number) =>
    page.evaluate(
      ({ version, width }) => {
        const element = {
          id: "mesh:floor",
          version,
          layer: "mesh",
          class: "chunk",
          bounds: [0, 0, 0, width, 1, width],
          pose: [0, 0, 0, 0, 0, 0, 1],
          createdAt: new Date().toISOString(),
          supersededAt: null,
          provenance: "observed",
          evidenceRefs: [],
        };
        window.dispatchEvent(
          new CustomEvent("fixture-state", {
            detail: { op: "upsert", element, version, ms: Date.now() },
          }),
        );
      },
      { version, width },
    );
  await page.route("**/api/v1/scenes/*/chunks**", (r) => r.fulfill({ status: 404 }));
  await page.route("**/api/v1/scenes/*/previews/**", (r) => r.fulfill({ status: 404 }));
  // The scale bar measures horizontal coverage in metres through the orbit target.
  const initial = await visibleWidth();
  await grow(state.scene.version + 1, 2);
  await expect.poll(visibleWidth).toBeLessThan(initial);
  await grow(state.scene.version + 2, 9);
  await expect.poll(visibleWidth).toBeGreaterThan(9);
  const fitted = await visibleWidth();
  const canvas = page.getByLabel("Scene orbit");
  await canvas.press("ArrowLeft");
  await canvas.press("+");
  await expect.poll(visibleWidth).toBeLessThan(fitted);
  const chosen = await visibleWidth();
  await grow(state.scene.version + 3, 18);
  await page.setViewportSize({ width: 844, height: 390 });
  await expect(page.locator(".stage")).toHaveCSS("width", "844px");
  await page.setViewportSize({ width: 390, height: 663 });
  await expect.poll(visibleWidth).toBe(chosen);
  await page.getByRole("button", { name: "Reset camera" }).tap();
  await expect.poll(visibleWidth).toBeGreaterThan(18);
});

test("Simulator stays legible without a published model", async ({ page }) => {
  const { state } = await place(page);
  await page.route("**/api/v1/scenes/*/agent", (r) =>
    r.fulfill({ json: { versions: [], tasks: [], steps: [] } }),
  );
  await page.goto("/scene.html#" + state.scene.id);
  await expect(page.locator(".stage")).toHaveAttribute("data-agent-empty", "true");
  const simulator = page.locator("nav").getByText("Simulator");
  const contrast = () =>
    simulator.evaluate((button) => {
      const style = getComputedStyle(button);
      // Composite translucent surfaces over white, the worst case for light text.
      const channels = (css: string) => css.match(/[\d.]+/g)!.map(Number);
      const foreground = channels(style.color);
      const background = [255, 255, 255];
      for (const layer of [
        getComputedStyle(button.parentElement!).backgroundColor,
        style.backgroundColor,
      ]) {
        const rgb = channels(layer);
        const a = rgb[3] ?? 1;
        for (let i = 0; i < 3; i++) background[i] = rgb[i]! * a + background[i]! * (1 - a);
      }
      const luminance = (rgb: number[]) => {
        const [r, g, b] = rgb
          .map((v) => v / 255)
          .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
        return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
      };
      const ratio = (luminance(foreground) + 0.05) / (luminance(background) + 0.05);
      return Math.max(ratio, 1 / ratio);
    });
  for (const [width, height] of [
    [390, 663],
    [820, 1106],
    [1440, 900],
  ] as const) {
    await page.setViewportSize({ width, height });
    await simulator.tap();
    await expect(simulator).toHaveAttribute("aria-pressed", "true");
    await expect(simulator).toHaveCSS("opacity", "1");
    await expect.poll(contrast).toBeGreaterThanOrEqual(4.5);
    await page.locator("nav").getByText("Scan").tap();
    await expect(simulator).toHaveCSS("opacity", "1");
    await expect.poll(contrast).toBeGreaterThanOrEqual(4.5);
  }
});
