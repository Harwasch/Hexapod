import { expect, type Locator } from "@playwright/test";

/** No native Safari control behind the scene border. Keep space for the chevron. */
export async function expectSceneSelect(field: Locator) {
  await expect(field).toHaveCSS("appearance", "none");
  await expect(field).not.toHaveCSS("background-image", "none");
  const padding = await field.evaluate((el) => parseFloat(getComputedStyle(el).paddingRight));
  expect(padding).toBeGreaterThanOrEqual(16);
}
