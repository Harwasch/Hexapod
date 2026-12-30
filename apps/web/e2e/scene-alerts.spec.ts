import { expect, test, type Page } from "@playwright/test";
import { shot } from "./clarityFixture";
import { timeMenu } from "./timelineAxis";
import { days } from "./lineFixture";

// Alerts in the owner's own words, on the line under a place (Dec 28 2026).
test.use({ trace: "off" });
const errors: string[] = [];
test.beforeEach(({ page }) => {
  errors.length = 0;
  page.on("pageerror", (e) => errors.push(e.message));
});
test.afterEach(() => expect(errors).toEqual([]));

const menu = (page: Page) => page.getByRole("group", { name: "What the line shows" });
const news = (page: Page) => page.locator(".line-news");
const hits = (page: Page) => page.locator(".trace[data-row=alerts] > g");
async function open(
  page: Page,
  width: number,
  tall: number,
  alerts: true | "off" = true,
  pausedUntil?: string,
) {
  await page.setViewportSize({ width, height: tall });
  const made = await days(page, { alerts, pausedUntil });
  await page.goto("/scene.html#" + made.scene.id);
  await expect(page.locator(".track")).toHaveAttribute("data-lanes", "3");
  await page.getByRole("button", { name: "Expand timeline" }).click();
  return made;
}
const show = (page: Page) => timeMenu(page, "alerts");

/** What an open page gets the moment a camera's stills matched an alert. */
async function happens(page: Page, made: Awaited<ReturnType<typeof open>>, ago = 1000) {
  const at = Date.now() - ago;
  const version = 201 + made.sent++;
  await page.evaluate((detail) => dispatchEvent(new CustomEvent("fixture-state", { detail })), {
    op: "event",
    ms: at,
    version,
    effectiveAt: made.iso(at),
    event: { ...made.hit(at), version },
  });
}

for (const [name, width, tall] of [
  ["desktop", 1440, 850],
  ["phone", 390, 844],
] as const)
  test(name + ": write an alert, reword it, silence it, hide it, remove it", async ({ page }) => {
    const made = await open(page, width, tall);
    // Marks of an alert that no longer exists are not on the line.
    await expect(hits(page)).toHaveCount(2);
    await timeMenu(page, "events");
    await expect(page.getByRole("button", { name: "Jump to Removed alert" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Jump to Back door opened" })).toHaveCount(2);
    await page.keyboard.press("Escape");
    await show(page);
    await shot(page, "alerts-menu-" + name);
    const box = page.getByRole("textbox", { name: "Tell me every time" });
    await box.fill("tell me every time the dog is on the sofa");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.getByRole("switch", { name: "The dog is on the sofa" })).toBeVisible();
    await expect(box).toHaveValue("");

    await page.getByRole("button", { name: "Edit The dog is on the sofa" }).click();
    await box.fill("The dog is on the bed");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("switch", { name: "The dog is on the bed" })).toBeVisible();
    expect(made.alerts.map((a) => a.text)).toEqual(["Back door opened", "The dog is on the bed"]);

    const bell = page.getByRole("button", { name: "Notify me: Back door opened" });
    await bell.click();
    await expect(bell).toHaveAttribute("aria-pressed", "false");
    await page.getByRole("switch", { name: "Back door opened" }).click();
    await expect(hits(page)).toHaveCount(0);
    await page.getByRole("switch", { name: "Back door opened" }).click();
    await expect(hits(page)).toHaveCount(2);

    await page.getByRole("button", { name: "Edit Back door opened" }).click();
    await page.getByRole("button", { name: "Remove alert" }).click();
    await expect(page.getByRole("switch", { name: "Back door opened" })).toHaveCount(0);
    await expect(hits(page)).toHaveCount(0);
    await expect(menu(page)).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
  });

test("a hit that just happened shows a notice that goes there", async ({ page }) => {
  const made = await open(page, 1440, 850);
  // Old news, such as what arrives after a pause, is only a mark.
  await happens(page, made, 600_000);
  await expect(hits(page)).toHaveCount(3);
  await expect(news(page)).toHaveCount(0);
  await happens(page, made);
  await expect(news(page)).toContainText("Back door opened");
  await expect(news(page)).toContainText("Door camera");
  await shot(page, "alerts-news");
  await news(page).getByRole("button", { name: "Back door opened" }).click();
  await expect(news(page)).toHaveCount(0);
  await expect(page.locator(".stage")).toHaveAttribute("data-at", /^\d+$/);
  await expect(page.locator(".line-when")).toContainText("Back door opened");
});

test("a silenced alert marks the line without a notice", async ({ page }) => {
  const made = await open(page, 1440, 850);
  await show(page);
  await page.getByRole("button", { name: "Notify me: Back door opened" }).click();
  await page.keyboard.press("Escape");
  if (await page.locator(".line-grip[aria-expanded=false]").count()) {
    await page.getByRole("button", { name: "Expand timeline" }).click();
  }
  await happens(page, made);
  await expect(hits(page)).toHaveCount(3);
  await expect(news(page)).toHaveCount(0);
});

test("opened, Alerts groups the individually named rules", async ({ page }) => {
  await open(page, 1440, 850);
  await expect(page.getByRole("button", { name: "Shrink timeline" })).toBeVisible();
  for (const label of ["Alerts", "People", "Changes"])
    await expect(page.locator(".line-name", { hasText: label })).toBeVisible();
  await show(page);
  await expect(page.getByRole("switch", { name: "Back door opened" })).toBeVisible();
  await page.keyboard.press("Escape");
  await shot(page, "alerts-open");
});

test("where the cameras are not checked there is nothing to type into", async ({ page }) => {
  await open(page, 1440, 850, "off");
  await expect(page.getByRole("button", { name: "Tell me when…" })).toHaveCount(0);
  await timeMenu(page, "rows");
  await expect(page.getByRole("switch", { name: "Changes" })).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
});

for (const [name, width] of [
  ["desktop", 1440],
  ["phone", 390],
] as const)
  test(name + ": a used up daily limit says until when alerts are paused", async ({ page }) => {
    const until = new Date(Date.now() + 3 * 3_600_000);
    await open(page, width, 850, true, until.toISOString());
    const words = /^Alerts paused until \d+:\d\d/;
    await expect(page.getByRole("img", { name: words })).toBeVisible();
    await show(page);
    await expect(menu(page).getByText(words)).toBeVisible();
    await shot(page, "alerts-paused-" + name);
  });
