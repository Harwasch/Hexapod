import type { Page } from "@playwright/test";

/**
 * The place page has two views, Scan and Simulator, and no buttons for the mesh, the camera
 * trail or the live layer (Dec 27 2026). Specs written against the old Real / Shape / Model /
 * Trail / Live buttons go through here: views click the switch, and the rest set layers
 * through the dev-only `sceneBench` hook, keeping the old buttons' meaning.
 */
interface Bench {
  visible: (name: string, on: boolean) => void;
}
const layerOf = { Shape: "Mesh", Trail: "Cameras", Live: "Live" } as const;
const attr = (layer: string) => "data-" + layer.replace(" ", "-").toLowerCase() + "-visible";

async function visible(page: Page, layer: string) {
  return (await page.locator(".stage").getAttribute(attr(layer))) === "true";
}
export async function setLayer(page: Page, layer: string, on: boolean) {
  await page.evaluate(
    ([name, value]) => (window as unknown as { sceneBench: Bench }).sceneBench.visible(name, value),
    [layer, on] as [string, boolean],
  );
}

export async function pick(page: Page, name: string) {
  // The hook appears when the place has joined, a moment after the switch does.
  await page.waitForFunction(() => "sceneBench" in window);
  // The trail used to be on when a place opened, and those specs toggle it from there.
  await page.evaluate(() => {
    const w = window as unknown as { sceneBench: Bench; oldDefaults?: true };
    if (!w.oldDefaults) w.sceneBench.visible("Cameras", true);
    w.oldDefaults = true;
  });
  const overlays = { Cameras: await visible(page, "Cameras"), Live: await visible(page, "Live") };
  if (name === "Shape") {
    for (const layer of ["Photo", "Agent model"]) await setLayer(page, layer, false);
    await setLayer(page, "Mesh", true);
  } else if (name in layerOf) {
    const layer = layerOf[name as keyof typeof layerOf];
    await setLayer(page, layer, !(await visible(page, layer)));
    return;
  } else {
    const simulated = (await page.locator(".room").getAttribute("data-sim")) === "true";
    const model = name === "Model" || name === "Simulator";
    if (await page.locator(".sheet-handle").isVisible())
      await page.locator(".sheet-handle").click();
    if (model !== simulated)
      await page
        .locator("nav")
        .getByRole("button", { name: model ? "Simulate" : "Return to place", exact: true })
        .click();
    else {
      // Return from a bench-only layer without toggling into the other view.
      await setLayer(page, "Photo", !model);
      await setLayer(page, "Agent model", model);
      await setLayer(page, "Mesh", false);
    }
  }
  // The old view buttons left the trail and live toggles as they were.
  for (const [layer, on] of Object.entries(overlays)) await setLayer(page, layer, on);
}
