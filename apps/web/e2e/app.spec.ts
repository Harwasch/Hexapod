import type { Page } from "@playwright/test";

import { API_RETRY_BUDGET_MS } from "../src/api/retryBudget";

import {
  addOnScreenCredit,
  expect,
  mockApi,
  RANCH_CENTER,
  RANCH_NAME,
  RANCH_SLUG,
  selectionState,
  selectObject,
  stageObjects,
  test,
  walnutSite,
} from "./fixtures";

// Allow the transport to finish waking attempts, then give the UI time to show the fallback.
const COLD_START_WAIT_MS = API_RETRY_BUDGET_MS + 15_000;

/** Ids of the plan overlay entities the map is drawing (passes, step markers, route). */
function entityIds(app: Page): Promise<string[]> {
  return app.evaluate(() => {
    const twin = (
      window as unknown as { __twin?: { viewer: { entities: { values: { id: string }[] } } } }
    ).__twin;
    return (twin?.viewer.entities.values ?? []).map((entity) => entity.id).sort();
  });
}

/**
 * Waits for the camera to stop (a flight landed): the map menu closes when the camera moves, and
 * a press during a flight is not on the place it will show.
 */
async function cameraAtRest(app: Page): Promise<void> {
  await expect
    .poll(
      () =>
        app.evaluate(() => {
          const twin = (window as unknown as { __twin?: { camera: { isMoving: boolean } } }).__twin;
          return twin ? !twin.camera.isMoving : false;
        }),
      { timeout: 30_000 },
    )
    .toBe(true);
  // The ground under a still camera keeps arriving for a moment.
  await app.waitForTimeout(1000);
}

/** Somewhere with no site, close enough that the ground under the pointer is real. */
async function overFarmland(app: Page): Promise<void> {
  await app.evaluate(() => {
    const twin = (
      window as unknown as {
        __twin?: {
          camera: {
            cancelFlight: () => void;
            setView: (lon: number, lat: number, h: number, hd: number, p: number) => void;
          };
        };
      }
    ).__twin;
    twin?.camera.cancelFlight();
    twin?.camera.setView(-119.9, 36.6, 1500, 0, -60);
  });
  // The globe drawn across the view: until it is, the ground under a press is the bare
  // ellipsoid, and heights sampled for an area's corners are nowhere near the ground.
  await expect
    .poll(
      () =>
        app.evaluate(() => {
          interface Twin {
            viewer: { canvas: HTMLCanvasElement };
            scene: {
              camera: { getPickRay: (p: { x: number; y: number }) => unknown };
              globe: { pick: (ray: unknown, scene: unknown) => unknown };
            };
          }
          const twin = (window as unknown as { __twin?: Twin }).__twin;
          if (!twin) return false;
          const { canvas } = twin.viewer;
          const { scene } = twin;
          return [0.2, 0.5, 0.8].every((fx) =>
            [0.2, 0.5, 0.8].every((fy) => {
              const ray = scene.camera.getPickRay({
                x: canvas.clientWidth * fx,
                y: canvas.clientHeight * fy,
              });
              return ray !== undefined && scene.globe.pick(ray, scene) !== undefined;
            }),
          );
        }),
      { timeout: 60_000 },
    )
    .toBe(true);
  await cameraAtRest(app);
}

/** Where the area editor's corner handles are on the screen, those the map itself shows. */
function cornersOnScreen(app: Page): Promise<{ id: string; x: number; y: number }[]> {
  return app.evaluate(() => {
    interface Twin {
      viewer: {
        canvas: HTMLCanvasElement;
        clock: { currentTime: unknown };
        entities: { values: { id: string; position?: { getValue: (t: unknown) => unknown } }[] };
      };
      scene: { cartesianToCanvasCoordinates: (p: unknown) => { x: number; y: number } | undefined };
    }
    const twin = (window as unknown as { __twin?: Twin }).__twin;
    if (!twin) return [];
    const canvas = twin.viewer.canvas;
    const rect = canvas.getBoundingClientRect();
    const corners: { id: string; x: number; y: number }[] = [];
    for (const entity of twin.viewer.entities.values) {
      if (!entity.id.startsWith("area-edit:vertex:")) continue;
      const position = entity.position?.getValue(twin.viewer.clock.currentTime);
      const at = position ? twin.scene.cartesianToCanvasCoordinates(position) : undefined;
      if (!at) continue;
      const x = rect.left + at.x;
      const y = rect.top + at.y;
      // Not under a panel: the press must land on the map.
      if (document.elementFromPoint(x, y) === canvas) corners.push({ id: entity.id, x, y });
    }
    return corners;
  });
}

function planEntityIds(app: Page): Promise<string[]> {
  return app.evaluate(() => {
    const twin = (
      window as unknown as { __twin?: { viewer: { entities: { values: { id: string }[] } } } }
    ).__twin;
    return (twin?.viewer.entities.values ?? [])
      .map((entity) => entity.id)
      .filter((id) => id.startsWith("mission:plan:"))
      .sort();
  });
}

test.describe("boot", () => {
  test("app boots, viewer initializes and onboarding shows", async ({ app }) => {
    await expect(app.getByTestId("onboarding")).toBeVisible();
    await expect(app.getByRole("heading", { name: "Explore the living world" })).toBeVisible();
    // At globe scale with no site, the status line sums up the catalog (the demo ranch and
    // the scan showcase); the camera readouts are developer telemetry and stay off unless
    // Settings › Advanced turns them on.
    await expect(app.getByTestId("status-fleet")).toContainText("2 sites · 6 machines");
    await expect(app.getByTestId("status-bar")).toHaveCount(0);
    const errors: string[] = [];
    app.on("pageerror", (e) => errors.push(e.message));
    await app.waitForTimeout(500);
    expect(errors).toEqual([]);
  });

  test("the scene clock advances, so a pure function of it is not a frozen frame", async ({
    app,
  }) => {
    // The Living Survey computes every frame as a pure function of `viewer.clock.currentTime`.
    // That is what makes it reproducible, and it also means a stopped clock and a motion model
    // with no motion in it are indistinguishable on screen — a tree that bends once and sits
    // there. The model was the culprit once; this pins the other candidate so the two can never
    // be confused again. `requestRenderMode` is on, so the question is real: the clock must tick
    // even on the frames the scene declines to draw.
    const readClock = () =>
      app.evaluate(() => {
        const twin = (
          window as unknown as {
            __twin?: {
              viewer: { clock: { currentTime: { dayNumber: number; secondsOfDay: number } } };
            };
          }
        ).__twin;
        const time = twin?.viewer.clock.currentTime;
        if (!time) throw new Error("scene handle missing");
        return time.dayNumber * 86400 + time.secondsOfDay;
      });
    const first = await readClock();
    await app.waitForTimeout(1000);
    const second = await readClock();
    // Roughly a second of scene time for a second of wall time, with wide tolerance: headless
    // GL here is SwiftShader and frames are slow, so the clock is checked for advancing rather
    // than for keeping time.
    expect(second - first).toBeGreaterThan(0.2);
    expect(second - first).toBeLessThan(30);
  });

  test("API failure does not crash the viewer", async ({ page }) => {
    test.setTimeout(COLD_START_WAIT_MS + 90_000);
    await mockApi(page, { apiDown: true });
    await page.goto("/");
    await expect(page.locator("canvas").first()).toBeVisible();
    await expect(page.getByText(/Waking the server/)).toBeVisible();
    await expect(page.getByTestId("notice-api-offline")).toBeVisible({
      timeout: COLD_START_WAIT_MS,
    });
    await expect(page.getByText(/Waking the server/)).toHaveCount(0);
    await expect(page.getByTestId("onboarding-demo")).toBeEnabled();
    // Sites are in the site switcher, behind the site's name at the top left.
    await page.getByTestId("project-card").getByRole("button").first().click();
    await expect(page.getByTestId(`site-row-${RANCH_SLUG}`)).toBeVisible();
    await expect(page.getByTestId("site-row-cesium-splat-demo")).toBeVisible();
    await expect(page.getByText("Built-in demo (API offline)")).toBeVisible();
  });
});

test.describe("catalog", () => {
  test("site catalog loads and fly-to-site works", async ({ app }) => {
    await app.getByTestId("onboarding-explore").click();
    // `s` opens the site switcher on its list of sites.
    await app.keyboard.press("s");
    await expect(app.getByTestId("site-switcher")).toBeVisible();
    // One name per site: the ranch by its project's, the scan showcase by its record's.
    const ranch = app.getByTestId(`site-row-${RANCH_SLUG}`);
    await expect(ranch).toContainText(RANCH_NAME);
    await expect(ranch).not.toContainText("Splat");
    await expect(ranch).toBeFocused();
    const scan = app.getByTestId("site-row-cesium-splat-demo");
    await expect(scan).toContainText("Cesium Gaussian splat demo");
    await expect(scan).toContainText("Splat");
    await ranch.click();
    await expect(app.getByTestId("site-switcher")).toHaveCount(0);
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, { timeout: 30_000 });
    // At the site the status line reports the site's own fleet, not the catalog's.
    await expect(app.getByTestId("status-fleet")).toContainText("Fleet:");
    await expect(app.getByTestId("status-fleet")).not.toContainText("site");
    // The scan showcase is where a reality model is: its strip names it by its record.
    await app.keyboard.press("s");
    await app.getByTestId("site-row-cesium-splat-demo").click();
    const strip = app.getByTestId("representation-switcher");
    await expect(strip).toBeVisible({ timeout: 30_000 });
    await expect(strip).toContainText("Cesium Gaussian splat demo");
  });

  test("a fly-to whose site record fails says so beside the switcher, and Retry flies on", async ({
    app,
  }) => {
    test.setTimeout(COLD_START_WAIT_MS + 90_000);
    // The site's record answers 503 (a cold or failing API). The camera still leaves on the
    // click, for the catalog summary's pose; the site never becomes active, so the pill has to
    // follow the flight's site to say why no model came.
    // The record alone: one path segment after /sites/ (not the list, not its bookmarks).
    const record = "**/api/v1/sites/*";
    await app.route(record, (route) =>
      route.fulfill({ status: 503, contentType: "application/json", body: '{"detail":"cold"}' }),
    );
    await app.getByTestId("onboarding-explore").click();
    await app.keyboard.press("s");
    await app.getByTestId("site-row-cesium-splat-demo").click();
    const load = app.getByTestId("site-load");
    await expect(app.getByText(/Waking the server/)).toBeVisible();
    await expect(load).toContainText("Couldn’t load the 3D model", {
      timeout: COLD_START_WAIT_MS,
    });
    await expect(app.getByTestId("representation-switcher")).toHaveCount(0);
    // The API recovers; Retry flies there again and the site loads.
    await app.unroute(record);
    await load.getByRole("button", { name: "Retry" }).click();
    await expect(app.getByTestId("representation-switcher")).toBeVisible({ timeout: 30_000 });
    await expect(app.getByText("Couldn’t load the 3D model")).toHaveCount(0);
  });

  test("representation switch keeps the camera", async ({ app }) => {
    await app.getByTestId("onboarding-scan").click();
    const switcher = app.getByTestId("representation-switcher");
    await expect(switcher).toBeVisible({ timeout: 30_000 });
    await expect(switcher.getByRole("radio", { name: /Splat/ })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    // Which engine draws the splat is a developer's comparison, in Settings › Advanced.
    await expect(switcher.getByTestId("splat-renderer")).toHaveCount(0);
    const readCamera = () =>
      app.evaluate(() => {
        interface Handle {
          viewer: {
            camera: {
              positionWC: { x: number; y: number; z: number };
              heading: number;
              pitch: number;
            };
          };
        }
        const camera = (window as unknown as { __twin?: Handle }).__twin?.viewer.camera;
        if (!camera) throw new Error("scene handle missing");
        return {
          x: camera.positionWC.x,
          y: camera.positionWC.y,
          z: camera.positionWC.z,
          heading: camera.heading,
          pitch: camera.pitch,
        };
      });
    // Wait for the arrival flight to settle before sampling the pose.
    await expect
      .poll(
        async () => {
          const a = await readCamera();
          await app.waitForTimeout(600);
          const b = await readCamera();
          return Math.abs(a.x - b.x) + Math.abs(a.y - b.y) + Math.abs(a.z - b.z);
        },
        { timeout: 30_000 },
      )
      .toBeLessThan(0.01);
    const before = await readCamera();
    await switcher.getByRole("radio", { name: /Mesh/ }).click();
    await expect(switcher.getByRole("radio", { name: /Mesh/ })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await app.waitForTimeout(800);
    // Cesium re-normalises the camera frame every frame; compare within float noise.
    const after = await readCamera();
    expect(Math.hypot(after.x - before.x, after.y - before.y, after.z - before.z)).toBeLessThan(
      1e-6,
    );
    expect(Math.abs(after.heading - before.heading)).toBeLessThan(1e-9);
    expect(Math.abs(after.pitch - before.pitch)).toBeLessThan(1e-9);
    await expect(switcher.getByRole("radio", { name: /Points/ })).toBeDisabled();
    // The fixture's mesh lives at example.invalid, so it never loads: the failure is said
    // beside the switch, with a way to try again, and trying again asks for it again.
    const load = app.getByTestId("site-load");
    await expect(load).toContainText("Couldn’t load the 3D model", { timeout: 30_000 });
    // Said once: the pill, not also a toast naming the asset's file.
    await expect(app.getByText(/failed to load/)).toHaveCount(0);
    const tilesetRequests: string[] = [];
    app.on("request", (request) => {
      if (request.url().includes("example.invalid/mesh")) tilesetRequests.push(request.url());
    });
    await load.getByRole("button", { name: "Retry" }).click();
    await expect.poll(() => tilesetRequests.length, { timeout: 15_000 }).toBeGreaterThan(0);
    await expect(load).toContainText("Couldn’t load the 3D model", { timeout: 30_000 });
    // Back to the splat: the mesh's failure is not said about it. (Ion is out of reach here,
    // so the splat is being asked for again; it used to keep the mesh's error from the start.)
    await switcher.getByRole("radio", { name: /Splat/ }).click();
    await expect(load).toContainText("Loading 3D model", { timeout: 5_000 });
  });

  test("layer toggle updates runtime state and About sheet shows provenance", async ({ app }) => {
    await app.getByTestId("tool-layers").click();
    await expect(app.getByTestId("layers-panel")).toBeVisible();
    await app.getByTestId("layers-filter").fill("world");
    const card = app.getByTestId("layer-card-esa-worldcover-2021");
    await expect(card).toBeVisible();
    await expect(app.getByTestId("layer-card-openstreetmap")).toHaveCount(0);
    await card.getByRole("switch").click();
    await expect(card.getByRole("switch")).toHaveAttribute("aria-checked", "true", {
      timeout: 20_000,
    });
    await expect(card).toContainText("Opacity", { timeout: 20_000 });
    await card.getByRole("button", { name: /About ESA WorldCover/ }).click();
    const about = app.getByTestId("layer-about");
    await expect(about).toBeVisible();
    await expect(about).toContainText("CC BY 4.0");
    await expect(about).toContainText("© ESA WorldCover project 2021");
    await expect(about).toContainText("Tree cover");
  });
});

/**
 * Publishes a Living Survey status from the scene, exactly as `LivingSurveyManager` does.
 *
 * The badge hangs off the `living` scene event, mirrored into the store by `SceneBridge`, and
 * this drives that real path end to end — the app's own emitter, its own subscription, its own
 * render. What it does not do is deform a tileset: making the manager publish `animating: true`
 * for real needs a rigged splat site loaded, which under SwiftShader is a two-minute test.
 * That half is covered where it belongs, in `livingSurveyScene.spec.ts`, which asserts the
 * scene sets `animating` from wind × attachment and clears it at calm. Between the two, the
 * chain from a moving tree to a visible badge is covered without either test pretending to do
 * the other's job.
 */
async function publishLiving(app: Page, animating: boolean): Promise<void> {
  await app.evaluate((moving) => {
    const twin = (
      window as unknown as { __twin?: { events: { emit: (name: string, value: unknown) => void } } }
    ).__twin;
    twin?.events.emit("living", {
      wind: { strength: moving ? 0.12 : 0, bearingDeg: 250 },
      animating: moving,
      sites: [
        {
          // The mocked catalog's demo site, standing in for a rigged one: the badge resolves
          // the name it shows from the catalog by id, and that is part of what is asserted.
          siteId: "11111111-1111-4111-8111-111111111111",
          siteSlug: "cesium-splat-demo",
          assetId: "22222222-2222-4222-8222-222222222222",
          phase: "ready",
          numSplats: 2000,
          displaced: moving,
          rigSourceNote: "synthetic tree, 6.0 m, 33 nodes (tools/captures/synthetic_tree.py)",
          maxDisplacementM: moving ? 0.195 : 0,
          sortStaleness: moving ? 9.7 : 0,
          motionPath: "gpu",
          cpuReason: null,
          motionMs: moving ? 0.42 : null,
          applyMs: moving ? 0.05 : null,
        },
      ],
    });
  }, animating);
}

test.describe("interaction", () => {
  test("right-clicking the world opens the map menu, and What's here the inspector", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-explore").click();
    await cameraAtRest(app);
    await app.mouse.click(720, 450, { button: "right" });
    const menu = app.getByRole("menu", { name: "Map" });
    await expect(menu).toBeVisible({ timeout: 15_000 });
    await expect(menu.getByRole("menuitem").first()).toBeFocused();
    await menu.getByRole("menuitem", { name: "What's here" }).click();
    await expect(app.getByTestId("map-menu")).toHaveCount(0);
    await expect(app.getByTestId("inspector")).toBeVisible({ timeout: 15_000 });
    await expect(app.getByTestId("inspector-position")).toContainText("°");
    await app.keyboard.press("Escape");
    await expect(app.getByTestId("inspector")).toHaveCount(0);
  });

  test("a left-click on empty ground does nothing, a right-drag still orbits, Escape closes the menu", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-explore").click();
    await cameraAtRest(app);
    await app.mouse.click(720, 450);
    // A pick is answered within a frame or two; give it many.
    await app.waitForTimeout(1500);
    await expect(app.getByTestId("inspector")).toHaveCount(0);
    expect(await entityIds(app)).not.toContain("selection-marker");
    await expect(app.getByTestId("map-menu")).toHaveCount(0);
    // A right-drag is an orbit, not a click: the view turns and no menu opens.
    const heading = () =>
      app.evaluate(
        () =>
          (
            window as unknown as { __twin?: { camera: { pose: () => { heading: number } } } }
          ).__twin?.camera.pose().heading ?? 0,
      );
    const before = await heading();
    await app.mouse.move(720, 450);
    await app.mouse.down({ button: "right" });
    await app.mouse.move(820, 450, { steps: 8 });
    await app.mouse.up({ button: "right" });
    await expect.poll(async () => Math.abs((await heading()) - before)).toBeGreaterThan(1);
    await app.waitForTimeout(800);
    await expect(app.getByTestId("map-menu")).toHaveCount(0);
    await cameraAtRest(app);
    await app.mouse.click(720, 450, { button: "right" });
    await expect(app.getByRole("menu", { name: "Map" })).toBeVisible({ timeout: 15_000 });
    await app.keyboard.press("Escape");
    await expect(app.getByTestId("map-menu")).toHaveCount(0);
    await expect(app.getByTestId("inspector")).toHaveCount(0);
  });

  test("Measure from here starts a distance at the point: one more click finishes it", async ({
    app,
  }) => {
    // Software GL draws the globe under the view slowly (`overFarmland` waits for it).
    test.setTimeout(150_000);
    await app.getByTestId("onboarding-explore").click();
    await overFarmland(app);
    await app.mouse.click(600, 450, { button: "right" });
    await app.getByRole("menuitem", { name: "Measure from here" }).click();
    await expect(app.getByTestId("measure-active")).toContainText("Two clicks");
    await app.mouse.click(820, 450);
    const list = app.getByRole("list", { name: "Measurements" });
    await expect(list.getByRole("listitem")).toHaveCount(1, { timeout: 15_000 });
    await expect(list).toContainText("ground");
    await app.keyboard.press("Escape");
    await expect(app.getByTestId("measure-active")).toHaveCount(0);
  });

  test("a double-click that ends a distance adds one measurement, not a second one of 0 mm", async ({
    app,
  }) => {
    test.setTimeout(150_000);
    await app.getByTestId("onboarding-explore").click();
    await overFarmland(app);
    await app.getByTestId("tool-measure").click();
    await app.getByTestId("measure-distance").click();
    await app.mouse.click(600, 450);
    await app.mouse.dblclick(820, 450);
    const list = app.getByRole("list", { name: "Measurements" });
    await expect(list.getByRole("listitem")).toHaveCount(1, { timeout: 15_000 });
    // Nothing half-started on the end point: a click away from it starts the next distance,
    // and only the click after that ends it.
    await app.mouse.click(700, 520);
    await app.waitForTimeout(400);
    await expect(list.getByRole("listitem")).toHaveCount(1);
    await app.mouse.click(860, 520);
    await expect(list.getByRole("listitem")).toHaveCount(2, { timeout: 15_000 });
    await expect(list).not.toContainText(/\b0 (mm|cm|m)\b/);
  });

  test("measurement tool can be entered and exited", async ({ app }) => {
    await app.getByTestId("tool-measure").click();
    await expect(app.getByTestId("measure-panel")).toBeVisible();
    await app.getByTestId("measure-distance").click();
    await expect(app.getByTestId("measure-active")).toContainText("Two clicks");
    await app.keyboard.press("Escape");
    await expect(app.getByTestId("measure-active")).toHaveCount(0);
    await app.getByTestId("measure-area").click();
    await expect(app.getByTestId("measure-active")).toBeVisible();
    await app.getByTestId("measure-area").click();
    await expect(app.getByTestId("measure-active")).toHaveCount(0);
  });

  test("the command box and keyboard shortcuts drive the UI", async ({ app }) => {
    await app.getByTestId("onboarding-explore").click();
    // ⌘K / Ctrl+K focuses the one box; with nothing typed it lists every action and its key.
    await app.keyboard.press("Control+k");
    const input = app.getByRole("combobox", { name: "Search, run an action or ask the agent" });
    await expect(input).toBeFocused();
    const results = app.getByRole("listbox", { name: "Results" });
    await expect(results.getByRole("option", { name: /Saved views/ })).toContainText("V");
    await app.keyboard.type("settings");
    // Enter runs the highlighted row: the Settings action, not the agent.
    await expect(results.getByRole("option", { selected: true })).toContainText("Settings");
    await app.keyboard.press("Enter");
    await expect(app.getByTestId("settings-sheet")).toBeVisible();
    await expect(app.getByRole("radiogroup", { name: "Quality preset" })).toBeVisible();

    // The developer readouts live behind Settings › Advanced, off until turned on.
    await expect(app.getByTestId("status-bar")).toHaveCount(0);
    await app.getByTestId("settings-advanced").getByText("Advanced").click();
    await app.getByRole("switch", { name: "Show developer readouts" }).click();
    await expect(app.getByTestId("status-bar")).toContainText("Alt");
    await expect(app.getByRole("radiogroup", { name: "Splat renderer" })).toBeVisible();
    await app.keyboard.press("Escape");
    await expect(app.getByTestId("settings-sheet")).toHaveCount(0);

    // "/" also focuses the box; Escape closes its list without running anything.
    await app.keyboard.press("/");
    await expect(input).toBeFocused();
    await app.keyboard.type("compare");
    await expect(results).toBeVisible();
    await app.keyboard.press("Escape");
    await expect(results).toHaveCount(0);
    await expect(app.getByTestId("compare-controls")).toHaveCount(0);

    // Local matches are listed above geocoded places: the highlighted best match is on top,
    // and a place that arrives a beat later lands below it rather than above.
    await app.route(/nominatim\.openstreetmap\.org/, (route) =>
      route.fulfill({
        json: [
          {
            display_name: "Layers Lake, Ontario",
            boundingbox: ["45.0", "45.1", "-79.1", "-79.0"],
          },
        ],
      }),
    );
    await app.keyboard.press("/");
    await app.keyboard.type("layers");
    await expect(results.getByRole("option", { name: /Layers Lake/ })).toBeVisible();
    const options = results.getByRole("option");
    await expect(options.first()).toHaveAttribute("aria-selected", "true");
    await expect(options.first()).toContainText("Layers");
    await expect(options.first()).not.toContainText("Layers Lake");
    await app.keyboard.press("Escape");

    await app.keyboard.press("l");
    await expect(app.getByTestId("layers-panel")).toBeVisible();
    await app.keyboard.press("Escape");
    await expect(app.getByTestId("layers-panel")).toHaveCount(0);

    // "?" lists every key, from the same registry the box shows its keys from.
    await app.keyboard.press("Shift+?");
    const sheet = app.getByTestId("shortcut-sheet");
    await expect(sheet).toBeVisible();
    await expect(sheet.getByRole("region", { name: "Camera" })).toContainText("Reset north");
    await expect(sheet).toContainText("Walk / explore mode");
    await expect(sheet.getByRole("region", { name: "General" })).toContainText("Map menu");
    await app.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
  });

  test("major UI is keyboard accessible", async ({ app }) => {
    await app.getByTestId("onboarding-explore").click();
    await app.getByTestId("command-input").focus();
    // Tab through the top-right controls to the tool rail; every stop must be a real control.
    for (let i = 0; i < 12; i++) {
      await app.keyboard.press("Tab");
      if (await app.getByTestId("tool-layers").evaluate((el) => el === document.activeElement))
        break;
    }
    await expect(app.getByTestId("tool-layers")).toBeFocused();
    await app.keyboard.press("Enter");
    await expect(app.getByTestId("layers-panel")).toBeVisible();
    await app.keyboard.press("Tab");
    await expect(app.getByTestId("tool-measure")).toBeFocused();
    const rail = app.getByRole("toolbar", { name: "Tools" });
    // Each enabled tool is labelled in words on the button itself.
    await expect(rail.getByRole("button")).toHaveText([
      ...(process.env.VITE_ENABLE_LAND_EXPLORATION === "true" ? ["Land"] : []),
      "Layers",
      "Measure",
      "Add",
      "Settings",
    ]);
    await expect(rail.getByRole("button", { name: "Layers" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    // The developer console left the rail for Settings › Advanced (and `D`).
    await expect(app.getByTestId("tool-dev")).toHaveCount(0);
    await app.getByTestId("tool-settings").click();
    await app.getByTestId("settings-advanced").getByText("Advanced").click();
    await app.getByRole("switch", { name: "Developer tools" }).click();
    await expect(app.getByTestId("dev-panel")).toBeVisible();
  });
});

test.describe("the HUD over the map", () => {
  test("the site switcher's menu opens over the tool rail, not under it", async ({ app }) => {
    await app.getByTestId("onboarding-explore").click();
    const rail = app.getByRole("toolbar", { name: "Tools" });
    await expect(rail).toBeVisible();
    await app.getByTestId("project-card").getByRole("button").first().click();
    const menu = app.getByRole("dialog", { name: "Switch site" });
    await expect(menu).toBeVisible();

    // The menu drops down the left edge, over the tool rail below the top bar. Hit-test the
    // overlap rather than reading z-index: what matters is which element takes the click.
    const owner = await app.evaluate(() => {
      const menu = document.querySelector(".mc-project__menu");
      const railRect = document.querySelector(".tool-rail")?.getBoundingClientRect();
      if (!menu || !railRect) return "missing";
      const menuRect = menu.getBoundingClientRect();
      const left = Math.max(menuRect.left, railRect.left);
      const right = Math.min(menuRect.right, railRect.right);
      const top = Math.max(menuRect.top, railRect.top);
      const bottom = Math.min(menuRect.bottom, railRect.bottom);
      // The menu has to be long enough to reach the rail for there to be anything to test.
      if (right - left < 2 || bottom - top < 2) return "no-overlap";
      const hit = document.elementFromPoint((left + right) / 2, (top + bottom) / 2);
      if (!hit) return "nothing";
      // Anything but the menu on top — the rail, or the region wrapping it — is the bug.
      return menu.contains(hit) ? "menu" : `${hit.tagName.toLowerCase()}.${hit.className}`;
    });
    expect(owner).toBe("menu");
  });

  test("the site switcher saves, opens and deletes the site's views, and leads to the other pages", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-demo").click();
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, {
      timeout: 30_000,
    });
    // `v` opens the switcher at its saved views, ready to name the current one.
    await app.keyboard.press("v");
    const switcher = app.getByTestId("site-switcher");
    await expect(switcher).toContainText(`Saved views · ${RANCH_NAME}`);
    await expect(switcher.getByTestId("saved-view-Overview")).toBeVisible();
    await expect(switcher.getByRole("textbox", { name: "View name" })).toBeFocused();
    // Escape from that field closes it and hands the keyboard back to the site's badge.
    await app.keyboard.press("Escape");
    await expect(switcher).toHaveCount(0);
    await expect(app.getByRole("button", { name: /switch site/ })).toBeFocused();
    await app.keyboard.press("v");
    await expect(switcher.getByRole("link", { name: /Scan gallery/ })).toHaveAttribute(
      "href",
      "/view.html",
    );
    await expect(switcher.getByRole("link", { name: /Data console/ })).toHaveAttribute(
      "href",
      "/admin.html",
    );
    await switcher.getByTestId("saved-view-Overview").click();
    await expect(switcher).toHaveCount(0);
  });

  test("the site switcher renames a site, asking for the write token when the API wants one", async ({
    page,
  }) => {
    const state = await mockApi(page, { otherSite: true, writeToken: "letmein" });
    await page.addInitScript(() =>
      window.localStorage.setItem(
        "twin.settings.v1",
        JSON.stringify({ state: { onboardingDismissed: true }, version: 1 }),
      ),
    );
    await page.goto("/");
    const badge = page.getByTestId("project-card").getByRole("button").first();
    await badge.click();
    const switcher = page.getByTestId("site-switcher");
    // The demo ranch is known by its project's name, which renaming its record would not
    // change.
    await expect(switcher.getByTestId(`site-row-${RANCH_SLUG}`)).toContainText(RANCH_NAME);
    await expect(switcher.getByTestId(`site-rename-${RANCH_SLUG}`)).toHaveCount(0);
    // At the grove, the badge is its name.
    await switcher.getByTestId("site-row-walnut-grove").click();
    await expect(page.getByTestId("project-title")).toHaveText("Walnut grove", {
      timeout: 30_000,
    });

    await badge.click();
    const row = switcher.getByTestId("site-row-walnut-grove");
    await row.hover();
    await switcher.getByTestId("site-rename-walnut-grove").click();
    const field = switcher.getByRole("textbox", { name: "New name for Walnut grove" });
    await expect(field).toBeFocused();
    // Escape puts the name back and leaves the switcher open.
    await field.fill("Elsewhere");
    await page.keyboard.press("Escape");
    await expect(field).toHaveCount(0);
    await expect(switcher).toBeVisible();
    await expect(row).toContainText("Walnut grove");

    await switcher.getByTestId("site-rename-walnut-grove").click();
    await field.fill("  North grove ");
    await page.keyboard.press("Enter");
    // This server wants the write token: the switcher asks for it in place.
    const token = switcher.getByTestId("write-token-form");
    await expect(token).toContainText("A write token is needed to rename sites");
    expect(state.unauthorized).toContain(`PATCH /api/v1/sites/${walnutSite.id}`);
    await expect(row).toContainText("Walnut grove");
    await token.getByTestId("write-token-input").fill("letmein");
    await token.getByTestId("write-token-save").click();

    await expect(row).toContainText("North grove");
    await expect(token).toHaveCount(0);
    // Everywhere else the site is named: the badge, and the command box.
    await expect(page.getByTestId("project-title")).toHaveText("North grove");
    await page.keyboard.press("Escape");
    await expect(switcher).toHaveCount(0);
    await page.keyboard.press("Control+k");
    await page.keyboard.type("north gro");
    await expect(page.getByTestId(`command-row-site-${walnutSite.id}`)).toContainText(
      "North grove",
    );
  });

  for (const viewport of [
    { name: "desktop", width: 1440, height: 900 },
    { name: "phone", width: 390, height: 844 },
  ]) {
    test.describe(`at ${viewport.name} size`, () => {
      test.use({ viewport: { width: viewport.width, height: viewport.height } });

      test("attribution stays on screen, and the setup advice is not what is on it", async ({
        app,
      }) => {
        await app.getByTestId("onboarding-explore").click();
        // Cesium ion's terms and Google Photorealistic 3D Tiles' terms both require the
        // credit to remain visible. It is a chip in the bottom bar (on a phone, a strip of its
        // own above the status line); it is never removed, hidden or folded behind a button.
        const credits = app.getByTestId("credits").locator(".cesium-viewer-bottom");
        await expect(credits).toBeVisible();
        await expect(credits.locator(".cesium-credit-logoContainer img")).toBeVisible();

        // What must NOT be on screen is CesiumJS's default-token setup advice, which is a
        // paragraph and inflates the chip into a slab over the globe.
        await expect(credits).not.toContainText("default ion access token");
        const box = await credits.boundingBox();
        expect(box?.height ?? 0).toBeLessThan(48);

        // It is demoted, not deleted: the "Data attribution" dialog still carries it, and the
        // dialog itself is reachable — it is hosted on <body>, over the HUD, not under it.
        const expand = credits.getByRole("button", { name: "Data attribution" });
        await expect(expand).toBeVisible();
        await expand.click();
        const dialog = app.getByRole("dialog", { name: "Data attribution" });
        await expect(dialog).toBeVisible();
        await expect(dialog).toContainText("default ion access token");
        await app.getByRole("button", { name: "Close data attribution" }).click();
        await expect(dialog).toBeHidden();

        // A provider's linked credit reads in the accent on the glass, in either theme and
        // when hovered: not the browser's default blue, nor the white and #48b that CesiumJS's
        // own stylesheet (appended after the app's) would give it.
        await addOnScreenCredit(
          app,
          '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>',
        );
        const link = credits.getByRole("link", { name: "© OpenStreetMap contributors" });
        await expect(link).toBeVisible();
        const expectAccent = async () => {
          const colours = await link.evaluate((el) => {
            const root = document.documentElement;
            const probe = document.body.appendChild(document.createElement("span"));
            probe.style.color = "var(--accent-strong)";
            const read = () => [getComputedStyle(el).color, getComputedStyle(probe).color];
            const dark = read();
            root.dataset.theme = "light";
            const light = read();
            delete root.dataset.theme;
            probe.remove();
            return { dark, light };
          });
          expect(colours.dark[0]).toBe(colours.dark[1]);
          expect(colours.light[0]).toBe(colours.light[1]);
          expect(colours.light[1]).not.toBe(colours.dark[1]);
        };
        await expectAccent();
        await link.hover();
        await expectAccent();
        const withLink = await credits.boundingBox();
        expect(withLink?.height ?? 0).toBeLessThan(48);
      });
    });
  }

  // Raw `page`, not the `app` fixture: that fixture seeds `twin.settings.v1` on every
  // navigation, which would wipe the dismissal this test reloads to check.
  test("the evaluation-token notice can be dismissed and stays dismissed", async ({ page }) => {
    await mockApi(page);
    // The notice is for whoever deployed this, so it rides the developer readouts. Seeded
    // only once: a reload must find the dismissal this test is about, not a fresh seed.
    await page.addInitScript(() => {
      if (!window.localStorage.getItem("twin.settings.v1"))
        window.localStorage.setItem(
          "twin.settings.v1",
          JSON.stringify({ state: { devReadouts: true }, version: 3 }),
        );
    });
    await page.goto("/");
    await expect(page.getByTestId("cesium-viewport")).toBeVisible();
    const notice = page.getByTestId("notice-default-token");
    await expect(notice).toBeVisible();
    await page.getByTestId("notice-default-token-dismiss").click();
    await expect(notice).toHaveCount(0);
    await page.reload();
    await expect(page.getByTestId("cesium-viewport")).toBeVisible();
    await expect(page.getByTestId("status-bar")).toContainText("Alt");
    await expect(page.getByTestId("notice-default-token")).toHaveCount(0);
  });
});

test.describe("living survey", () => {
  test("the Simulated badge is on screen exactly while the motion is", async ({ app }) => {
    await app.getByTestId("onboarding-explore").click();
    const badge = app.getByTestId("simulated-badge");
    // Nothing is moving, so nothing is claimed.
    await expect(badge).toHaveCount(0);

    await publishLiving(app, true);
    await expect(badge).toBeVisible();
    await expect(badge).toContainText("Simulated motion");
    await expect(badge).toContainText("Modelled wind");
    // The name the site is known by, so a viewer can tell which thing on screen is modelled.
    await expect(badge).toContainText("Cesium Gaussian splat demo");
    // Announced rather than merely coloured: the amber says nothing to a screen reader.
    await expect(badge).toHaveAttribute("role", "status");
    // The claims it must never make.
    await expect(badge).not.toContainText("m/s");
    await expect(badge).not.toContainText("wind from");
    await expect(badge).not.toContainText("measured");

    await publishLiving(app, false);
    await expect(badge).toHaveCount(0);
  });
});

test.describe("add data", () => {
  test("validates input before submitting and persists a site", async ({ page }) => {
    let created: unknown = null;
    await mockApi(page, { onCreateSite: (body) => (created = body) });
    await page.addInitScript(() =>
      window.localStorage.setItem(
        "twin.settings.v1",
        JSON.stringify({ state: { onboardingDismissed: true }, version: 1 }),
      ),
    );
    await page.goto("/");
    await expect(page.getByTestId("status-line")).toBeVisible();
    await page.getByTestId("tool-add").click();
    const sheet = page.getByTestId("add-panel");
    await expect(sheet).toBeVisible();
    // Uploading leads; linking something already hosted is the second tab.
    await expect(sheet.getByTestId("capture-dropzone")).toBeVisible();
    await expect(page.getByTestId("site-submit")).toHaveCount(0);
    await sheet.getByRole("radio", { name: /Link a source/ }).click();
    await page.getByTestId("site-submit").click();
    await expect(sheet.getByText("Give it a name")).toBeVisible();
    await expect(sheet.getByText("Paste or upload a GeoJSON Polygon footprint.")).toBeVisible();
    await expect(sheet.getByText(/numeric Cesium ion asset ID/)).toBeVisible();
    expect(created).toBeNull();

    await page.getByTestId("site-name-input").fill("Orchard block A");
    await page.getByTestId("asset-id-input").fill("12abc");
    await page.getByTestId("footprint-input").fill('{"type":"Point","coordinates":[0,0]}');
    await page.getByTestId("site-submit").click();
    await expect(sheet.getByText("Footprint must be a Polygon or MultiPolygon")).toBeVisible();
    expect(created).toBeNull();

    await page.getByTestId("asset-id-input").fill("4547222");
    await page
      .getByTestId("footprint-input")
      .fill(
        '{"type":"Polygon","coordinates":[[[-122.14,47.64],[-122.13,47.64],[-122.13,47.65],[-122.14,47.65],[-122.14,47.64]]]}',
      );
    await expect(sheet.getByText(/Area/)).toBeVisible();
    await page.getByTestId("site-submit").click();
    await expect(sheet).toHaveCount(0);
    expect(created).toMatchObject({
      name: "Orchard block A",
      assets: [
        { representation: "gaussian-splat", source: { type: "cesium-ion", assetId: 4547222 } },
      ],
    });
    await expect(page.getByText("Orchard block A added")).toBeVisible();
  });

  test("layer form rejects bad URL templates", async ({ app }) => {
    // "Link a hosted source" from the command box opens Add on its second tab.
    await app.getByTestId("command-input").fill("hosted source");
    await app.getByTestId("command-input").press("Enter");
    await expect(app.getByTestId("add-panel")).toBeVisible();
    await app.getByTestId("add-tab-imagery").click();
    await app.getByTestId("layer-name").fill("My tiles");
    await app.getByTestId("layer-url").fill("https://tiles.example.com/{z}/{x}.png");
    await app.getByTestId("layer-submit").click();
    await expect(app.getByText("The template must contain {y}.")).toBeVisible();
    await app.getByTestId("layer-url").fill("javascript:alert(1)");
    await app.getByTestId("layer-submit").click();
    await expect(app.getByText("Only http(s) URLs are supported.")).toBeVisible();
  });
});

test.describe("mission control", () => {
  test("view tabs switch between map, plan and fleet; plan detail shows on map", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-demo").click();
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, {
      timeout: 30_000,
    });
    await expect(app.locator('[data-testid^="machine-marker-"]')).toHaveCount(6);
    await app.getByTestId("view-tab-plan").click({ force: true });
    await expect(app.getByTestId("plans-panel")).toBeVisible();
    // A drawer, not a window over the map: the tool panel it replaced is gone, the map stays.
    await expect(app.getByTestId("layers-panel")).toHaveCount(0);
    await app.getByTestId("plan-thistle").click({ force: true });
    await expect(app.getByTestId("plan-detail")).toContainText(
      "Mow yellow star thistle on the west grassland",
    );
    await expect(app.getByTestId("plan-show-on-map")).toBeVisible();
    await app.waitForTimeout(700);
    // The window animates in; a positional click can land on the map mid-transition.
    await app.getByTestId("plan-show-on-map").dispatchEvent("click");
    // The plan window stays open; the plan's zones are drawn on the map with passes and markers.
    await expect.poll(async () => (await planEntityIds(app)).length).toBeGreaterThanOrEqual(4);
    await app.getByTestId("view-tab-fleet").click({ force: true });
    await expect(app.getByTestId("fleet-panel")).toContainText("TR-07 Harrier");
    await app.getByTestId("toggle-work-log").click({ force: true });
    await expect(app.getByTestId("work-log")).toContainText("Treatment log");
    await app.getByTestId("fleet-row-TR-04").click({ force: true });
    // The Fleet drawer stays open beside the map; the machine's card opens next to it.
    await expect(app.getByTestId("selection-card").last()).toContainText("TR-04 Kestrel");
    await expect(app.getByTestId("fleet-panel")).toBeVisible();
    const drawer = await app.getByTestId("fleet-panel").boundingBox();
    const card = await app.getByTestId("selection-card").last().boundingBox();
    if (!drawer || !card) throw new Error("the drawer or the card is not laid out");
    expect(card.x + card.width).toBeLessThanOrEqual(drawer.x + 1);
    // The map beside it still takes clicks: another machine's marker selects that machine.
    await app.getByTestId("machine-marker-TR-12").dispatchEvent("click");
    await expect(app.getByTestId("selection-card").last()).toContainText("TR-12 Pipit");
    await expect(app.getByTestId("fleet-panel")).toBeVisible();
  });

  test("the agent drafts a plan from a sentence in the bar and the operator approves it", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-demo").click();
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, {
      timeout: 30_000,
    });
    // The demo agent has simulated threads running, so its card shows; an idle one never says so.
    await expect(app.getByText("Agent idle")).toHaveCount(0);
    await app.getByTestId("command-input").fill("Mow Z-21 weekly with one mower");
    await app.getByTestId("command-input").press("Enter");
    await expect(app.getByTestId("plan-card")).toBeVisible({ timeout: 15_000 });
    await expect(app.getByTestId("plan-review")).toBeVisible({ timeout: 30_000 });
    await expect(app.getByTestId("plan-source")).toContainText(/Claude|Rule-based/);
    await expect(app.getByTestId("plan-review")).toContainText("Z-21");
    await expect(app.getByTestId("plan-schedule")).toBeVisible();
    // The status line carries the agent's latest line; the chevron opens the whole thread.
    await app.getByTestId("agent-stream-toggle").click();
    await expect(app.getByTestId("agent-stream")).toContainText("Drafted");
    await app.getByTestId("agent-stream-toggle").click();
    await expect(app.getByTestId("agent-stream")).toHaveCount(0);
    // The draft is drawn on the map: coverage passes for Z-21 (the fence strip's passes split
    // where it turns, so several strokes), a step marker, no route (one zone).
    await expect
      .poll(async () => [
        ...new Set((await planEntityIds(app)).map((id) => id.replace(/(passes:Z-21):\d+$/, "$1"))),
      ])
      .toEqual(["mission:plan:passes:Z-21", "mission:plan:step:Z-21"]);
    // Plain words in the bar change the open draft.
    await app.getByTestId("command-input").fill("use TR-12 as well");
    await app.getByTestId("command-input").press("Enter");
    await expect(app.getByTestId("plan-changes")).toContainText("Added machine TR-12", {
      timeout: 15_000,
    });
    await app.getByTestId("plan-approve").dispatchEvent("click");
    await expect(app.getByTestId("plan-detail")).toContainText("Mow Z-21 weekly with one mower");
    await expect(app.getByTestId("plan-detail")).toContainText("Scheduled");
    await expect(app.getByTestId("plan-detail")).toContainText("STEPS");
    await app.getByTestId("plan-lifecycle").dispatchEvent("click");
    await expect(app.getByTestId("plan-detail")).toContainText("Dispatched");
    // Revising keeps the plan's identity and lifecycle and adds a revision to its history.
    await app.getByText("Revise with agent").dispatchEvent("click");
    await expect(app.getByTestId("plan-card")).toBeVisible();
    await app.getByTestId("command-input").fill("Mow Z-21 weekly with two mowers");
    await app.getByTestId("command-input").press("Enter");
    await expect(app.getByTestId("plan-review")).toBeVisible({ timeout: 30_000 });
    await app.getByTestId("plan-approve").dispatchEvent("click");
    await expect(app.getByTestId("plan-detail")).toContainText("rev 2", { timeout: 15_000 });
    await expect(app.getByTestId("plan-detail")).toContainText("Dispatched");
    await app.getByText("All plans").dispatchEvent("click");
    await expect(app.getByTestId("plans-panel")).toContainText("Mow Z-21 weekly with two mowers");
    await expect(app.getByTestId("plans-panel")).not.toContainText("with one mower");
  });

  test("a draft is rehearsed before approval: ghosts, raised hands and the count on Approve", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-demo").click();
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, {
      timeout: 30_000,
    });
    // The creek draw: its lanes run along Figueroa Creek (the demo ranch's NHD line).
    await app.getByTestId("command-input").fill("Mow Z-08 with one mower");
    await app.getByTestId("command-input").press("Enter");
    await expect(app.getByTestId("plan-review")).toBeVisible({ timeout: 30_000 });
    await expect(app.getByTestId("plan-approve")).toHaveText("Approve plan");
    await app.getByTestId("plan-rehearse").dispatchEvent("click");
    await expect(app.getByTestId("rehearsal-clock")).toContainText("sim · 300×", {
      timeout: 30_000,
    });
    await expect(app.getByTestId("plan-rehearsal")).toContainText("SIMULATED REHEARSAL");
    await expect.poll(() => entityIds(app)).toContain("rehearsal:ghost:TR-04");
    // The plan's own passes give way to the rehearsal's lanes.
    await expect
      .poll(
        async () => (await entityIds(app)).filter((id) => id.startsWith("rehearsal:lane:")).length,
      )
      .toBeGreaterThan(0);
    await app.getByTestId("rehearsal-skip").dispatchEvent("click");
    const summary = app.getByTestId("rehearsal-summary");
    await expect(summary).toContainText("inside the 15 m buffer of Figueroa Creek");
    await expect(summary).toContainText(
      "Creek: USGS National Hydrography Dataset (demo ranch data)",
    );
    await expect(summary).toContainText("Limits: assumed per machine class");
    await expect(app.getByTestId("plan-approve")).toHaveText(/^Approve despite \d+ hands?$/);
    const approve = await app.getByTestId("plan-approve").textContent();
    // Hands are grouped by rule with a count; on the map they stand in counting clusters.
    const group = app.getByTestId("rehearsal-hand-group").first();
    await expect(group).toContainText(/Inside a creek buffer\s*\d+ lanes?/);
    await expect
      .poll(
        async () => (await entityIds(app)).filter((id) => id.startsWith("rehearsal:hand:")).length,
      )
      .toBeGreaterThan(0);
    // Without a saved Land there is no terrain to work out the workable ground from: say so.
    await expect(app.getByTestId("rehearsal-workable").last()).toContainText(
      "Save this ground as a Land (or open the Land it is on) to read its terrain",
    );
    // A hand opens with its rule; leaving its lane out says so and rehearses without it.
    await group.locator("button").first().dispatchEvent("click");
    await app
      .getByTestId("rehearsal-hand")
      .first()
      .locator("button")
      .first()
      .dispatchEvent("click");
    await expect(app.getByTestId("rehearsal-hand").first()).toContainText(
      "Assumed buffer for a robotic brush mower: 15 m",
    );
    await app.getByTestId("rehearsal-leave-out").dispatchEvent("click");
    await expect(app.getByTestId("rehearsal-left-out")).toContainText(
      "Left out of this draft's preview: Z-08 lane",
    );
    // The approved plan still drives that lane: its hands still count.
    await expect(app.getByTestId("rehearsal-left-out")).toContainText("still count");
    await expect(app.getByTestId("plan-approve")).toHaveText(approve ?? "");
    // Stopping clears the map and the count.
    await app.getByTestId("rehearsal-stop").dispatchEvent("click");
    await expect(app.getByTestId("plan-rehearsal")).toHaveCount(0);
    await expect(app.getByTestId("plan-approve")).toHaveText("Approve plan");
    await expect
      .poll(async () => (await entityIds(app)).some((id) => id.startsWith("rehearsal:")))
      .toBe(false);
  });

  test("a plan can be made anywhere: click the ground, the agent outlines it and drafts", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-explore").click({ force: true });
    // Somewhere with no site, close enough that the ground under a click is real.
    await app.evaluate(() => {
      const twin = (
        window as unknown as {
          __twin?: {
            camera: {
              cancelFlight: () => void;
              setView: (lon: number, lat: number, h: number, hd: number, p: number) => void;
            };
          };
        }
      ).__twin;
      twin?.camera.cancelFlight();
      twin?.camera.setView(-119.9, 36.6, 1500, 0, -60);
    });
    await app.getByTestId("view-tab-plan").click({ force: true });
    await expect(app.getByTestId("plans-panel")).toContainText("Anywhere", { timeout: 15_000 });
    await app.getByTestId("command-input").fill("3D scan this field into a splat");
    await app.getByTestId("command-input").press("Enter");
    await expect(app.getByTestId("plan-awaiting-ground")).toBeVisible({ timeout: 15_000 });
    await expect(app.getByTestId("status-agent")).toContainText("Click the ground");
    // One click on the map: the mapped field under it becomes the ground, corners on the map.
    const canvas = app.locator("canvas").first();
    const box = await canvas.boundingBox();
    if (!box) throw new Error("no canvas");
    await app.mouse.click(box.x + box.width * 0.3, box.y + box.height * 0.6);
    await expect(app.getByTestId("plan-ground")).toContainText("Test Field", { timeout: 20_000 });
    await expect(app.getByTestId("plan-ground")).toContainText("OpenStreetMap");
    await expect.poll(() => entityIds(app)).toContain("area-edit:vertex:0");
    await expect(app.getByTestId("plan-review")).toBeVisible({ timeout: 30_000 });
    await expect.poll(() => planEntityIds(app)).toContain("mission:plan:passes:A-01");
    // What the agent assumed is a row of chips; tapping one changes the plan.
    await expect(app.getByTestId("assume-deadline")).toContainText("14 days");
    await app.getByTestId("assume-passes").dispatchEvent("click");
    await app.getByTestId("assume-passes-two").dispatchEvent("click");
    await expect(app.getByTestId("plan-changes")).toContainText("Machine-hours 147 → 294", {
      timeout: 15_000,
    });
    await expect(app.getByTestId("assume-passes")).toContainText("Two passes");
    // A dragged corner redrafts for the new outline: the ground row's acreage changes.
    const groundBefore = await app.getByTestId("plan-ground").textContent();
    await app.evaluate(() => {
      const twin = (
        window as unknown as {
          __twin?: { events: { emit: (name: string, payload: unknown) => void } };
        }
      ).__twin;
      twin?.events.emit("area-edit", {
        zoneId: "A-01",
        footprint: {
          type: "Polygon",
          coordinates: [
            [
              [-119.91, 36.59],
              [-119.89, 36.59],
              [-119.89, 36.61],
              [-119.91, 36.61],
              [-119.91, 36.59],
            ],
          ],
        },
      });
    });
    // The drafting state can pass within a frame on a fast mock, so assert the outcome.
    await expect(app.getByTestId("plan-ground")).not.toHaveText(groundBefore ?? "", {
      timeout: 30_000,
    });
    await expect(app.getByTestId("plan-review")).toBeVisible({ timeout: 30_000 });
    await app.getByTestId("plan-approve").dispatchEvent("click");
    await expect(app.getByTestId("plan-detail")).toContainText("3D scan this field into a splat");
    await expect(app.getByTestId("plan-detail")).toContainText("A-01 Test Field");
  });

  test("Plan here outlines the ground at the point; a right-click on a corner removes it", async ({
    app,
  }) => {
    // Software GL draws the globe under the view slowly (`overFarmland` waits for it).
    test.setTimeout(150_000);
    await app.getByTestId("onboarding-explore").click({ force: true });
    await overFarmland(app);
    await app.mouse.click(720, 450, { button: "right" });
    await app.getByRole("menuitem", { name: "Plan here" }).click();
    // The spot first: the mapped field under it is the ground, and the card waits for the goal.
    await expect(app.getByTestId("plan-ground")).toContainText("Test Field", { timeout: 20_000 });
    await expect(app.getByTestId("plan-idle")).toBeVisible();
    await expect.poll(() => entityIds(app)).toContain("area-edit:vertex:3");
    // While its corners are being edited, the right button is the area's: it removes the corner
    // under it, and no menu opens.
    await expect.poll(async () => (await cornersOnScreen(app)).length).toBeGreaterThan(0);
    const [corner] = await cornersOnScreen(app);
    if (!corner) throw new Error("no corner on screen");
    await app.mouse.click(corner.x, corner.y, { button: "right" });
    await expect.poll(() => entityIds(app)).not.toContain("area-edit:vertex:3");
    await app.waitForTimeout(500);
    await expect(app.getByTestId("map-menu")).toHaveCount(0);
    // Then the sentence: the card drafts it on the ground it already has.
    await app.getByTestId("command-input").fill("3D scan this field into a splat");
    await app.getByTestId("command-input").press("Enter");
    await expect(app.getByTestId("plan-review")).toBeVisible({ timeout: 30_000 });
  });

  test("the agent answers on the status line and the layer favourites toggle overlays", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-demo").click();
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, {
      timeout: 30_000,
    });
    // The site's fleet, counted the way the Fleet window counts it, and labelled simulated.
    await expect(app.getByTestId("status-fleet")).toContainText(
      "Fleet: 4 working · 2 need attention",
    );
    await expect(app.getByTestId("status-fleet")).toContainText("simulated");
    // An instruction highlights "Ask the agent", so Enter asks rather than searches.
    await app.getByTestId("command-input").fill("where is TR-07");
    await expect(app.getByTestId("command-row-agent")).toHaveAttribute("aria-selected", "true");
    await app.keyboard.press("Enter");
    await expect(app.getByTestId("status-agent")).toContainText("Locating TR-07 Harrier");
    await expect(app.getByTestId("selection-card").last()).toContainText("Service due");
    await app.getByTestId("command-input").fill("hide zones");
    await app.keyboard.press("Enter");
    await expect(app.getByTestId("status-agent")).toContainText("Zones off");
    await expect(app.locator('[data-testid^="zone-chip-"]')).toHaveCount(0);
    // The quick toggles are the favourites at the top of Layers, not pills over the map.
    await expect(app.getByTestId("layer-favourites")).toHaveCount(0);
    await app.getByTestId("tool-layers").click();
    await expect(app.getByTestId("pill-zones")).toHaveAttribute("aria-pressed", "false");
    await app.getByTestId("pill-zones").click({ force: true });
    await expect(app.getByTestId("pill-zones")).toHaveAttribute("aria-pressed", "true");
    await expect(app.locator('[data-testid^="zone-chip-"]').first()).toBeAttached();
    await app.keyboard.press("Escape");
    await expect(app.getByTestId("selection-card")).toHaveCount(0);
  });

  test("the demo ranch opens with every zone and machine in frame", async ({ app }) => {
    await app.setViewportSize({ width: 1440, height: 900 });
    await expect(app.getByTestId("onboarding")).toContainText("simulated");
    await app.getByTestId("onboarding-demo").click();
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, {
      timeout: 30_000,
    });
    await cameraAtRest(app);
    const overlays = app.locator('[data-testid^="zone-chip-"], [data-testid^="machine-marker-"]');
    await expect(overlays).toHaveCount(9);
    // Every chip and marker is drawn, and whole on the screen: the arrival frames them all.
    await expect
      .poll(
        () =>
          overlays.evaluateAll((nodes) =>
            nodes
              .filter((node) => {
                const box = node.getBoundingClientRect();
                const shown = getComputedStyle(node).visibility !== "hidden";
                return !(
                  shown &&
                  box.left >= 0 &&
                  box.top >= 0 &&
                  box.right <= window.innerWidth &&
                  box.bottom <= window.innerHeight
                );
              })
              .map((node) => node.getAttribute("data-testid")),
          ),
        { timeout: 30_000 },
      )
      .toEqual([]);
  });

  test("from far away a site is one pin with its name and a count", async ({ app }) => {
    await app.getByTestId("onboarding-demo").click();
    await expect(app.locator('[data-testid^="machine-marker-"]')).toHaveCount(6, {
      timeout: 30_000,
    });
    const setHeight = (height: number) =>
      app.evaluate(
        (h) => {
          const twin = (
            window as unknown as {
              __twin?: {
                camera: {
                  cancelFlight: () => void;
                  setView: (lon: number, lat: number, h: number, hd: number, p: number) => void;
                };
              };
            }
          ).__twin;
          twin?.camera.cancelFlight();
          twin?.camera.setView(h.longitude, h.latitude, h.height, 0, -90);
        },
        { ...RANCH_CENTER, height },
      );
    await setHeight(400_000);
    const pin = app.getByTestId("site-pin");
    await expect(pin).toBeVisible({ timeout: 15_000 });
    await expect(pin).toContainText(RANCH_NAME);
    await expect(pin).toContainText("9");
    await expect(app.locator('[data-testid^="machine-marker-"]')).toHaveCount(0);
    await expect(app.locator('[data-testid^="zone-chip-"]')).toHaveCount(0);
    await setHeight(3_000);
    await expect(app.getByTestId("site-pin")).toHaveCount(0, { timeout: 15_000 });
    await expect(app.locator('[data-testid^="machine-marker-"]')).toHaveCount(6);
  });

  test("the rehearsal leaves the map with its plan card: another tab, All plans, another site", async ({
    app,
  }) => {
    // Three rehearsals; on a CI runner's software WebGL each takes the better part of 20 s.
    test.setTimeout(240_000);
    const onMap = async () =>
      (await entityIds(app)).filter((id) => id.startsWith("rehearsal:")).length;
    const draftAndRehearse = async () => {
      if ((await app.getByTestId("plan-review").count()) === 0) {
        await app.getByTestId("command-input").fill("Mow Z-08 with one mower");
        await app.getByTestId("command-input").press("Enter");
        await expect(app.getByTestId("plan-review")).toBeVisible({ timeout: 30_000 });
      }
      await app.getByTestId("plan-rehearse").dispatchEvent("click");
      await expect(app.getByTestId("rehearsal-clock")).toBeVisible({ timeout: 30_000 });
      await expect.poll(onMap).toBeGreaterThan(0);
    };
    await app.getByTestId("onboarding-demo").click();
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, {
      timeout: 30_000,
    });
    await draftAndRehearse();
    // The Fleet tab: its ghosts, hands and lanes leave as the card does.
    await app.getByTestId("view-tab-fleet").click({ force: true });
    await expect.poll(onMap).toBe(0);
    // The Plans window may still be fading out under Fleet's (slowly, at a CI frame rate);
    // it has already left the accessibility tree, and its card with it.
    await expect(app.getByRole("region", { name: "Plan draft" })).toHaveCount(0);
    await expect(app.getByTestId("plan-review")).toHaveCount(0, { timeout: 60_000 });
    // The draft waits on the Plan tab, not rehearsing until asked again.
    await app.getByTestId("view-tab-plan").click({ force: true });
    await expect(app.getByTestId("plan-review")).toBeVisible();
    await expect(app.getByTestId("plan-rehearsal")).toHaveCount(0);
    await expect.poll(onMap).toBe(0);
    await draftAndRehearse();
    await app.getByText("All plans").dispatchEvent("click");
    await expect(app.getByTestId("plan-review")).toHaveCount(0);
    await expect.poll(onMap).toBe(0);
    // Another site: the card closes with the project, and nothing of the run stays behind.
    await draftAndRehearse();
    await app.getByRole("button", { name: /switch site/ }).click();
    await app.getByTestId("site-row-cesium-splat-demo").click();
    await expect(app.getByTestId("plan-review")).toHaveCount(0);
    await expect.poll(onMap).toBe(0);
  });
});

test.describe("a scan object in the selection card", () => {
  /** Presses a key with nothing focused, the way a person would from the map. */
  async function fromMap(app: Page, key: string): Promise<void> {
    await app.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await app.keyboard.press(key);
  }

  async function loadDemo(app: Page): Promise<void> {
    await app.getByTestId("onboarding-demo").click();
    await expect(app.getByTestId("project-card")).toContainText(RANCH_NAME, {
      timeout: 30_000,
    });
  }

  test("one press of B is the brush, and one press of V the saved views", async ({ app }) => {
    await loadDemo(app);
    await stageObjects(app);
    const card = app.getByTestId("selection-card");
    const switcher = app.getByTestId("site-switcher");
    await fromMap(app, "b");
    await expect(card).toHaveAttribute("data-kind", "object");
    await expect(card.getByTestId("object-paint-hint")).toContainText("Shift adds");
    expect((await selectionState(app)).mode).toBe("paint");
    await expect(switcher).toHaveCount(0);
    await fromMap(app, "b");
    await expect(card).toHaveCount(0);
    expect((await selectionState(app)).mode).toBe("pick");

    await fromMap(app, "v");
    await expect(switcher).toContainText(`Saved views · ${RANCH_NAME}`);
    await expect(card).toHaveCount(0);
    expect((await selectionState(app)).mode).toBe("pick");
    await app.keyboard.press("Escape");
    await expect(switcher).toHaveCount(0);

    // Both are in the shortcut sheet, from the one registry.
    await fromMap(app, "Shift+?");
    const sheet = app.getByTestId("shortcut-sheet");
    await expect(sheet.getByRole("region", { name: "Objects" })).toContainText(
      "Paint to select objects",
    );
    await expect(sheet.getByRole("region", { name: "Tools" })).toContainText("Saved views");
    await app.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
  });

  test("one Escape does one thing: the brush, then the object, then the panel", async ({ app }) => {
    await app.getByTestId("onboarding-explore").click();
    await stageObjects(app);
    await selectObject(app, [3, 2, 1]);
    const card = app.getByTestId("selection-card");
    await expect(card).toHaveAttribute("data-kind", "object");
    await fromMap(app, "l");
    await expect(app.getByTestId("layers-panel")).toBeVisible();
    await fromMap(app, "b");
    await expect(card.getByTestId("object-paint-hint")).toBeVisible();

    await fromMap(app, "Escape");
    await expect(card.getByTestId("object-paint-hint")).toHaveCount(0);
    expect(await selectionState(app)).toMatchObject({ mode: "pick", selected: 3 });
    await expect(card).toHaveAttribute("data-kind", "object");
    await expect(app.getByTestId("layers-panel")).toBeVisible();

    await fromMap(app, "Escape");
    await expect(card).toHaveCount(0);
    expect((await selectionState(app)).selected).toBeNull();
    await expect(app.getByTestId("layers-panel")).toBeVisible();

    await fromMap(app, "Escape");
    await expect(app.getByTestId("layers-panel")).toHaveCount(0);
  });

  test("Tab moves focus from the page's body, and cycles only from the card", async ({ app }) => {
    await app.getByTestId("onboarding-explore").click();
    await stageObjects(app);
    await selectObject(app, [3, 2, 1]);
    const card = app.getByTestId("selection-card");
    await expect(card.getByTestId("object-candidates")).toHaveText("3 of 3");
    // On the body Tab is the browser's: focus moves on, the candidates stay.
    await fromMap(app, "Tab");
    expect(await app.evaluate(() => document.activeElement !== document.body)).toBe(true);
    await app.keyboard.press("Tab");
    await app.keyboard.press("Tab");
    expect((await selectionState(app)).index).toBe(0);
    await expect(card.getByTestId("object-candidates")).toHaveText("3 of 3");
    // With the card itself focused (a click on it), Tab and Shift+Tab cycle.
    await card.focus();
    await app.keyboard.press("Tab");
    await expect(card.getByTestId("object-candidates")).toHaveText("2 of 3");
    await app.keyboard.press("Shift+Tab");
    await expect(card.getByTestId("object-candidates")).toHaveText("3 of 3");
    // A button in the card keeps Tab's meaning: it moves on to the next one.
    await card.getByRole("button", { name: "Next candidate" }).focus();
    await app.keyboard.press("Tab");
    await expect(card.getByTestId("object-candidates")).toHaveText("3 of 3");
    // `]` cycles from anywhere but a field.
    await fromMap(app, "]");
    await expect(card.getByTestId("object-candidates")).toHaveText("2 of 3");
    await expect(card.getByTestId("object-label")).toHaveText("Conifer");
  });

  test("an object picked replaces the machine's card, and a machine the object's", async ({
    app,
  }) => {
    await loadDemo(app);
    await expect(app.locator('[data-testid^="machine-marker-"]')).toHaveCount(6);
    await stageObjects(app);
    const cards = app.getByTestId("selection-card");
    await app.getByTestId("machine-marker-TR-04").dispatchEvent("click");
    await expect(cards).toHaveCount(1);
    await expect(cards).toContainText("TR-04 Kestrel");

    await selectObject(app, [3, 2, 1]);
    await expect(cards).toHaveAttribute("data-kind", "object");
    await expect(cards).toHaveCount(1);
    await expect(cards).not.toContainText("TR-04");
    expect((await selectionState(app)).mission).toBeNull();

    await app.getByTestId("machine-marker-TR-04").dispatchEvent("click");
    await expect(cards).toContainText("TR-04 Kestrel");
    await expect(cards).toHaveCount(1);
    expect((await selectionState(app)).selected).toBeNull();
  });
});

test.describe("a scan object's card on a touch screen", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("offers New, Add and Remove and a brush size instead of Shift, Alt and the wheel", async ({
    app,
  }) => {
    await app.getByTestId("onboarding-explore").click();
    await stageObjects(app);
    await selectObject(app, [3, 2, 1], 1);
    const card = app.getByTestId("selection-card");
    await expect(card).toHaveAttribute("data-kind", "object");
    // No keyboard to name: no Tab or [ ] hint beside the arrows, no key cap on the brush.
    await expect(card.locator("kbd")).toHaveCount(0);
    await card.getByRole("button", { name: "Paint to select" }).tap();
    await expect(card.getByTestId("object-paint-hint")).toContainText("with a finger");
    await expect(card.getByTestId("object-paint-hint")).not.toContainText("Shift");
    const modes = card.getByRole("radiogroup", { name: "What a stroke does" });
    await modes.getByRole("radio", { name: "Remove" }).tap();
    await expect(modes.getByRole("radio", { name: "Remove" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await card.getByRole("button", { name: "Larger brush" }).tap();
    await expect(card).toContainText("23 px");
    const dir = process.env.CARD_SHOTS_DIR;
    if (dir) await app.screenshot({ path: `${dir}/phone-touch-object-card.png` });
  });
});
