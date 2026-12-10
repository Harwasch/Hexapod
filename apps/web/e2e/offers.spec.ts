import { expect, test, type Page } from "@playwright/test";

type Payload = Record<string, unknown>;

async function stubOffers(page: Page, statuses = [202]) {
  const views: Payload[] = [];
  const reservations: Payload[] = [];
  await page.route("**/api/v1/offers/views", async (route) => {
    views.push(route.request().postDataJSON() as Payload);
    await route.fulfill({ status: 202, json: { status: "received" } });
  });
  await page.route("**/api/v1/offers/reservations", async (route) => {
    reservations.push(route.request().postDataJSON() as Payload);
    const status = statuses[Math.min(reservations.length - 1, statuses.length - 1)] ?? 202;
    await route.fulfill({
      status,
      json: status === 202 ? { status: "received" } : { detail: "Try later" },
    });
  });
  return { views, reservations };
}

async function fillForm(page: Page, slug: "restoration" | "zone-0") {
  const form = page.getByRole("form", { name: "Reserve a 2027 slot" });
  await form.getByLabel("Name", { exact: true }).fill("Alex Field");
  await form.getByLabel("Email", { exact: true }).fill("alex@example.com");
  await form.getByLabel("Organisation").fill("Local habitat crew");
  await form
    .getByLabel("Your role")
    .selectOption(slug === "restoration" ? "Restoration contractor" : "Homeowner");
  await form
    .getByLabel(slug === "restoration" ? "Site (city or county)" : "County")
    .fill("Marin County");
  if (slug === "restoration") await form.getByLabel("Acres, roughly").fill("10");
  else await form.getByLabel("Home city").fill("Mill Valley");
  await form.getByLabel("When").selectOption("Spring 2027");
  await form.getByLabel("Notes").fill("Please get in touch.");
  return form;
}

for (const [path, heading] of [
  ["/offers", "Pick your ground."],
  ["/offers/restoration", "Invasive plants, pulled by robot."],
  ["/offers/zone-0", "Five feet. Kept clear."],
] as const) {
  test(`${path} is deep-linkable, light and fits a phone`, async ({ page }) => {
    const { views } = await stubOffers(page);
    const heavy: string[] = [];
    // Restoration's 3D hero loads three.js after the first paint (lab/boot.ts); nothing else may.
    const banned =
      path === "/offers/restoration"
        ? /cesium|spark|posthog|google-analytics/i
        : /cesium|three\.js|spark|posthog|google-analytics/i;
    page.on("request", (request) => {
      if (banned.test(request.url())) heavy.push(request.url());
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${path}?ref=eci-josh`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(heading);
    await expect.poll(() => views.length).toBe(1);
    expect(views[0]).toMatchObject({
      offerSlug: path.split("/").at(-1),
      ref: "eci-josh",
      priceVersion: "2027-test-01",
    });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    expect(heavy).toEqual([]);
    await page.reload();
    await expect.poll(() => views.length).toBe(2);
    expect(views[0]?.id).not.toBe(views[1]?.id);
  });
}

test("offer index preserves the campaign on links and has three upcoming services", async ({
  page,
}) => {
  const { views } = await stubOffers(page);
  await page.goto("/offers?ref=eci-josh");
  await expect(page.locator(".coming li")).toHaveCount(3);
  await page.getByRole("link", { name: /Invasive follow-up/ }).click();
  await expect(page).toHaveURL(/\/offers\/restoration\/?\?ref=eci-josh/);
  await expect.poll(() => views.length).toBe(2);
  expect(views[1]).toMatchObject({ offerSlug: "restoration", ref: "eci-josh" });
});

for (const slug of ["restoration", "zone-0"] as const) {
  test(`${slug} reservation validates and captures offer, ref and viewed price`, async ({
    page,
  }) => {
    const { views, reservations } = await stubOffers(page);
    await page.goto(`/offers/${slug}?ref=eci-josh`);
    const submit = page.getByRole("button", { name: "Reserve a 2027 slot" });
    await submit.click();
    expect(reservations).toHaveLength(0);
    await expect(page.getByLabel("Name", { exact: true })).toBeFocused();
    await expect(page.getByLabel("Name", { exact: true })).toHaveAttribute("aria-invalid", "true");
    await expect(page.locator(".field-error").first()).toHaveText("Required");
    const form = await fillForm(page, slug);
    await submit.click();
    await expect(form.getByRole("status")).toContainText("Reserved for 2027");
    expect(reservations).toHaveLength(1);
    expect(reservations[0]).toMatchObject({
      offerSlug: slug,
      ref: "eci-josh",
      viewId: views[0]?.id,
      priceVersion: "2027-test-01",
      name: "Alex Field",
      email: "alex@example.com",
      organisation: "Local habitat crew",
      siteLocation: "Marin County",
      approxAcres: slug === "restoration" ? 10 : null,
      homeCity: slug === "zone-0" ? "Mill Valley" : null,
      timing: "Spring 2027",
      website: "",
    });
    await expect(page.getByRole("button", { name: "Reservation received" })).toBeDisabled();
    expect(new URL(page.url()).search).toBe("?ref=eci-josh");
  });
}

test("a rate-limited send retains data and retries with the same request id", async ({ page }) => {
  const { reservations } = await stubOffers(page, [429, 202]);
  await page.goto("/offers/restoration");
  const form = await fillForm(page, "restoration");
  const submit = form.getByRole("button", { name: "Reserve a 2027 slot" });
  await submit.click();
  await expect(form.getByRole("status")).toContainText("wait a minute");
  await expect(form.getByLabel("Email", { exact: true })).toHaveValue("alex@example.com");
  await submit.click();
  await expect(form.getByRole("status")).toContainText("Reserved for 2027");
  expect(reservations[0]?.id).toBe(reservations[1]?.id);
  expect(reservations[1]?.ref).toBeNull();
});

test("tracking failure never prevents reserving and no full URL or personal data enters views", async ({
  page,
}) => {
  const { reservations, views } = await stubOffers(page);
  await page.route("**/api/v1/offers/views", (route) => route.abort());
  await page.goto("/offers/zone-0?ref=person%40example.com&email=private%40example.com");
  const form = await fillForm(page, "zone-0");
  await form.getByRole("button", { name: "Reserve a 2027 slot" }).click();
  await expect(form.getByRole("status")).toContainText("Reserved for 2027");
  expect(reservations[0]?.ref).toBeNull();
  expect(views).toEqual([]);
});

test("the scene can be paused and played by keyboard", async ({ page }) => {
  await stubOffers(page);
  await page.goto("/offers/zone-0");
  const toggle = page.locator(".scene-toggle");
  await expect(toggle).toHaveAccessibleName("Pause animation");
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(toggle).toHaveAccessibleName("Play animation");
  expect(
    await page.locator(".scene").evaluate((el) =>
      el
        .getAnimations({ subtree: true })
        .filter((a) => a instanceof CSSAnimation)
        .every((a) => a.playState === "paused"),
    ),
  ).toBe(true);
  await toggle.press("Enter");
  await expect(toggle).toHaveAccessibleName(/Pause animation|Replay animation/);
});

test("dragging across the scene scrubs the visit before and after", async ({ page }) => {
  await stubOffers(page);
  await page.goto("/offers/zone-0");
  const stage = page.locator(".scene-stage");
  const box = await stage.boundingBox();
  if (!box) throw new Error("no scene");
  await page.mouse.move(box.x + box.width - 2, box.y + box.height / 2);
  await page.mouse.down();
  await expect(stage).toHaveAttribute("aria-valuenow", /^(99|100)$/);
  await page.mouse.move(box.x + 2, box.y + box.height / 2, { steps: 6 });
  await expect(stage).toHaveAttribute("aria-valuenow", /^[01]$/);
  await page.mouse.up();
  await stage.focus();
  for (let i = 0; i < 10; i += 1) await page.keyboard.press("ArrowRight");
  await expect(stage).toHaveAttribute("aria-valuenow", "100");
});

test("phones get a thumb-reachable reserve button that steps aside at the form", async ({
  page,
}) => {
  await stubOffers(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/offers/restoration");
  const dock = page.locator("[data-dock]");
  await expect(dock).toBeInViewport();
  const box = await dock.boundingBox();
  expect(box && box.y + box.height).toBeGreaterThan(844 - 90);
  expect(box?.height).toBeGreaterThanOrEqual(44);
  await dock.click();
  await expect(page.getByRole("form")).toBeInViewport();
  await expect(dock).toHaveAttribute("data-hidden", "");
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(dock).toBeHidden();
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });
  test("restoration shows the 3D hero's still poster with the finished numbers", async ({
    page,
  }) => {
    await stubOffers(page);
    await page.goto("/offers/restoration");
    await expect(page.locator("[data-lab-stage]")).toHaveAttribute("data-gl", "still");
    await expect(page.locator(".lab-poster img")).toBeVisible();
    await expect(page.locator(".lab-sim")).toHaveText("Simulated");
    await expect(page.locator("[data-counter=removed]")).toHaveText("412");
    await expect(page.locator(".lab-pause")).toBeHidden();
    await page.getByRole("link", { name: "Reserve", exact: true }).click();
    await expect(page.getByRole("form")).toBeInViewport();
  });
  for (const slug of ["zone-0"]) {
    test(`${slug} shows the finished, still scene`, async ({ page }) => {
      await stubOffers(page);
      await page.goto(`/offers/${slug}`);
      await expect(page.locator(".scene-label")).toContainText("Simulated");
      await expect(page.locator(".scene-toggle")).toBeHidden();
      expect(
        await page.locator(".scene").evaluate((el) =>
          el
            .getAnimations({ subtree: true })
            .filter((a) => a instanceof CSSAnimation)
            .every((a) => a.playState !== "running"),
        ),
      ).toBe(true);
      expect(
        await page.evaluate(() => getComputedStyle(document.documentElement).scrollBehavior),
      ).toBe("auto");
      await page
        .getByRole("link", { name: /Reserve/ })
        .first()
        .click();
      await expect(page.getByRole("form")).toBeInViewport();
    });
  }
});

test.describe("without JavaScript", () => {
  test.use({ javaScriptEnabled: false });
  test("content and prices are readable but the form cannot leak a native GET submission", async ({
    page,
  }) => {
    await page.goto("/offers/restoration");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(
      "Invasive plants, pulled by robot.",
    );
    await expect(page.locator(".lab-poster img")).toBeVisible();
    await expect(page.getByRole("cell", { name: "$450" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Reserve a 2027 slot" })).toBeDisabled();
    expect(await page.locator("form [name]").count()).toBe(0);
  });
});
