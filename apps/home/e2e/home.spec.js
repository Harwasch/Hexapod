import { expect, test } from "@playwright/test";

const PLACES =
  "factory warehouse depot construction store farm garden recovery lumberyard substation living";

// Whatever a test does, nothing may break and nothing may be asked of another site: the page has no
// server behind it, and the drone order is a preview that sends nothing.
test.beforeEach(async ({ page, baseURL }) => {
  page.faults = [];
  page.on("pageerror", (e) => page.faults.push(e.message));
  page.on("console", (m) => m.type() === "error" && page.faults.push(m.text()));
  page.on("response", (r) => r.status() >= 400 && page.faults.push(`${r.status()} ${r.url()}`));
  page.on("request", (r) => {
    if (!/^(data|blob):/.test(r.url()) && !r.url().startsWith(baseURL)) page.faults.push(r.url());
    if (r.method() !== "GET") page.faults.push(`${r.method()} ${r.url()}`);
  });
});
test.afterEach(({ page }) => expect(page.faults).toEqual([]));

/** How many different colours a canvas shows: a blank one has one or two. */
const colours = (page, id) =>
  page.evaluate((id) => {
    const from = document.getElementById(id);
    const to = Object.assign(document.createElement("canvas"), { width: 64, height: 64 });
    const c = to.getContext("2d", { willReadFrequently: true });
    c.drawImage(from, 0, 0, 64, 64);
    const px = new Uint32Array(c.getImageData(0, 0, 64, 64).data.buffer);
    return new Set(px).size;
  }, id);
const drawn = (page, id) =>
  expect.poll(() => colours(page, id), { timeout: 60_000 }).toBeGreaterThan(200);

const sideways = (page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("draws every section and never scrolls sideways", async ({ page }) => {
  await page.goto("/");
  await drawn(page, "c-hero");
  for (const id of [
    "w-hand",
    "w-drone",
    "s-twin",
    "c-live",
    "c-sim",
    "c-time",
    "p-scan",
    "p-sim",
  ]) {
    await page.evaluate(
      (id) => document.getElementById(id).scrollIntoView({ block: "center" }),
      id,
    );
    await drawn(page, id);
  }
  expect(await sideways(page)).toBeLessThanOrEqual(0);
});

test("keeps the header's button its own size after scrolling", async ({ page }) => {
  await page.goto("/");
  const pill = page.locator("nav .pill");
  await expect(pill).toHaveClass(/away/);
  await page.evaluate(() => document.getElementById("c-live").scrollIntoView());
  await expect(pill).not.toHaveClass(/away/);
  expect((await pill.boundingBox()).width).toBeLessThan(200);
});

test("opens every place", async ({ page }, info) => {
  test.skip(info.project.name === "tablet", "the same files as on desktop");
  await page.goto("/");
  await drawn(page, "c-hero");
  const picks = page.locator("#reel button");
  expect((await picks.evaluateAll((b) => b.map((x) => x.dataset.p))).sort()).toEqual(
    PLACES.split(" ").sort(),
  );
  for (const p of PLACES.split(" ").slice(1)) {
    await page.evaluate((p) => document.querySelector(`[data-p=${p}]`).click(), p);
    await expect(page.locator(`[data-p=${p}]`)).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator(`[data-p=${p}]`)).toHaveAttribute("aria-busy", "false", {
      timeout: 60_000,
    });
    await drawn(page, "c-hero");
  }
});

test("offers the phone scan: a QR code on a computer, the page itself on a phone", async ({
  page,
}, info) => {
  await page.goto("/");
  await page.locator(".hero [data-scan]").click();
  await page.locator("#by-phone").click();
  if (info.project.name === "phone") {
    await expect(page).toHaveURL(/#scan$/);
    // Grey until it films; then the colour comes in.
    await page.locator("#rec").click();
    await drawn(page, "k-view");
  } else await expect(page.locator("#qr")).toBeVisible();
});

test("the drone order can't be sent", async ({ page }) => {
  await page.goto("/#drone-scan");
  await drawn(page, "k-ship");
  const fields = ["o-name", "o-street", "o-city", "o-state", "o-zip", "o-mail"];
  for (const id of fields) await page.locator(`#${id}`).fill("12345");
  await expect(page.locator("#next")).toBeDisabled();
  await page.locator("#o-mail").press("Enter");
  await expect(page).toHaveURL(/#drone-scan$/);
});

for (const id of ["help-scan", "help-fix", "help-delete"])
  test(`opens ${id}`, async ({ page }) => {
    await page.goto(`/#${id}`);
    await expect(page.locator(`#${id} h1, #${id} h2`).first()).toBeVisible();
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });
