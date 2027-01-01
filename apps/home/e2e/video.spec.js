import { expect, test } from "@playwright/test";

// The quick video after a drone request: the last page asks for it, a phone's page sends it.
const TOKEN = "q3VtN8sYw1Zr5KdLx7Bm2AqW9eRt4uYp";

test.beforeEach(({ page }) => {
  page.faults = [];
  page.on("pageerror", (e) => page.faults.push(e.message));
});
test.afterEach(({ page }) => expect(page.faults).toEqual([]));

/** Our API, and storage behind the addresses it gives. */
async function server(page, { lose = 0, received = false, status } = {}) {
  const state = { received, steps: [], stored: {}, lose };
  await page.route(/\/scan-requests\/video/, (route) => {
    const asked = route.request().postDataJSON();
    const step = /video\/(\w+)$/.exec(route.request().url())?.[1] ?? "start";
    state.steps.push([step, asked]);
    if (status) return route.fulfill({ status, json: {} });
    if (step === "start") return route.fulfill({ json: { size: 4, urls: ["/part/1", "/part/2"] } });
    if (step === "finish") state.received = true;
    return route.fulfill({ json: { received: state.received } });
  });
  await page.route("**/part/*", (route) => {
    if (state.lose-- > 0) return route.abort();
    const n = route.request().url().at(-1);
    state.stored[n] = route.request().postData();
    return route.fulfill({ headers: { ETag: `"${n}"` }, body: "" });
  });
  return state;
}
const film = (page) =>
  page
    .locator("#file")
    .setInputFiles({ name: "a.mov", mimeType: "video/quicktime", buffer: Buffer.from("abcdefg") });

async function reserve(page, video) {
  await page.route("**/deposit", (r) => r.fulfill({ json: { key: null } }));
  await page.route("https://photon.komoot.io/**", (r) => r.fulfill({ json: { features: [] } }));
  await page.route("**/v1/scan-requests", (r) => r.fulfill({ status: 202, json: { video } }));
  await page.goto("/#drone-scan");
  await page.locator("#q-kind label", { hasText: "Farm" }).click();
  await page.locator("#q-size label").first().click();
  await page.locator("[name=place]").fill("1 Main St");
  await page.locator("[name=name]").fill("Ada");
  await page.locator("[name=email]").fill("a@example.com");
  await page.locator("#send").click();
  await page.locator("#by-card").click();
  await expect(page.locator("#paid")).toBeVisible();
}

test("asks for a video once the request is in, and says when it has come", async ({ page }) => {
  const state = await server(page);
  await reserve(page, TOKEN);
  await expect(page.locator("#show-us")).toBeVisible();
  await expect(page.locator("#leave")).toHaveText("Skip");
  await expect(page.locator("#leave")).toBeInViewport();
  const link = `${new URL(page.url()).origin}/video#${TOKEN}`;
  if (await page.evaluate(() => matchMedia("(pointer: coarse) and (hover: none)").matches)) {
    await expect(page.locator("#to-phone")).toBeHidden();
    await expect(page.locator("#film-here")).toHaveAttribute("href", link);
  } else {
    await expect(page.locator("#film-here")).toBeHidden();
    await expect(page.locator("#film-code svg")).toBeVisible();
    await page.evaluate(() => {
      Object.defineProperty(navigator, "clipboard", {
        value: { writeText: async (t) => (window.copied = t) },
      });
    });
    await page.locator("#film-link").click();
    await expect(page.locator("#film-link")).toContainText("Copied");
    expect(await page.evaluate(() => window.copied)).toBe(link);
  }
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
  ).toBeLessThanOrEqual(0);
  state.received = true;
  await expect(page.locator("#got-film")).toBeVisible({ timeout: 30000 });
  await expect(page.locator("#show-us")).toBeHidden();
  await expect(page.locator("#leave")).toHaveText("Done");
});

test("asks for no video when there is no link to send it to", async ({ page }) => {
  await server(page);
  await reserve(page, undefined);
  await expect(page.locator("#show-us")).toBeHidden();
  await expect(page.locator("#leave")).toHaveText("Done");
});

test("sends a phone's video in parts, through a dropped connection", async ({ page }) => {
  const state = await server(page, { lose: 1 });
  await page.goto(`/video#${TOKEN}`);
  await expect(page.locator("#take")).toBeVisible();
  await expect(page.locator("#file")).toHaveAttribute("capture", "environment");
  await film(page);
  await expect(page.locator("#say")).toHaveText("Thank you", { timeout: 30000 });
  await expect(page.locator("#tick")).toBeVisible();
  expect(state.stored).toEqual({ 1: "abcd", 2: "efg" });
  expect(state.steps).toEqual([
    ["status", { token: TOKEN }],
    ["start", { token: TOKEN, type: "video/quicktime", size: 7 }],
    ["finish", { token: TOKEN, parts: ['"1"', '"2"'] }],
  ]);
});

test("keeps the video for another try when the connection is gone", async ({ page }) => {
  const state = await server(page, { lose: 99 });
  await page.goto(`/video#${TOKEN}`);
  await film(page);
  await expect(page.locator("#again")).toBeVisible({ timeout: 40000 });
  await expect(page.locator("#wrong")).toHaveText("The connection dropped.");
  state.lose = 0;
  await page.locator("#again").click();
  await expect(page.locator("#say")).toHaveText("Thank you", { timeout: 30000 });
});

test("says so when the video is in already, or the link has ended", async ({ page }) => {
  await server(page, { received: true });
  await page.goto(`/video#${TOKEN}`);
  await expect(page.locator("#say")).toHaveText("Thank you");
  await page.unroute(/\/scan-requests\/video/);
  await server(page, { status: 410 });
  await page.reload();
  await expect(page.locator("#say")).toHaveText("This link has ended");
  await expect(page.locator("#take")).toBeHidden();
});
