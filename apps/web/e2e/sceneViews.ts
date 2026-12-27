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
async function set(page: Page, layer: string, on: boolean) {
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
    for (const layer of ["Photo", "Agent model"]) await set(page, layer, false);
    await set(page, "Mesh", true);
  } else if (name in layerOf) {
    const layer = layerOf[name as keyof typeof layerOf];
    await set(page, layer, !(await visible(page, layer)));
    return;
  } else {
    const label = name === "Model" ? "Simulator" : name === "Real" ? "Scan" : name;
    await page.locator("nav").getByRole("button", { name: label, exact: true }).click();
  }
  // The old view buttons left the trail and live toggles as they were.
  for (const [layer, on] of Object.entries(overlays)) await set(page, layer, on);
}
