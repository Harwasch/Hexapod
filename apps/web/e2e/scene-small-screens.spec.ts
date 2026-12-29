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

test("the phone code opens in the sheet and a tall roster scrolls inside it", async ({ page }) => {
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
  await page.goto("/scene.html?scan#" + state.scene.id);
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

test("losing a track clears its picture without replacing the mounted video", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 663 });
  const { state, sensor } = await place(page);
  // Simulate a player that retains its final decoded frame on detach.
  await page.route(/\/livekit-client\.js(\?|$)/, (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `
      export const RoomEvent=new Proxy({},{get:(_,key)=>key}),Track={Kind:{Video:"video"}}
      export class Room {
        callbacks={}
        remoteParticipants=new Map()
        localParticipant={publishData:async()=>{}}
        on(key,fn){this.callbacks[key]=fn}
        async connect(){
          const person={identity:"sensor:${sensor.id}"}
          this.remoteParticipants.set(person.identity,person)
          const canvas=document.createElement("canvas")
          const stream=canvas.captureStream(5)
          const track={kind:"video",attach:v=>{v.srcObject=stream},detach:()=>{},getRTCStatsReport:async()=>new Map()}
          this.callbacks.TrackSubscribed(track,null,person)
          canvas.getContext("2d").fillRect(0,0,100,100)
          addEventListener("lose-video",()=>this.callbacks.TrackUnsubscribed(track,null,person))
        }
        async disconnect(){}
      }`,
    }),
  );
  await page.goto("/scene.html#" + state.scene.id);
  const video = page.locator("video");
  await expect(video).toBeVisible();
  const original = await video.elementHandle();
  await page.locator(".camera-open").tap();
  await page.evaluate(() => window.dispatchEvent(new Event("lose-video")));
  await expect(page.locator(".offline-device")).toHaveCount(1);
  await expect(page.locator(".offline-device")).toBeVisible();
  await expect(video).toBeHidden();
  await expect(video).toHaveJSProperty("srcObject", null);
  expect(await video.evaluate((node, first) => node === first, original)).toBe(true);
});
